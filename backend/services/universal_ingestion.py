
import os
import uuid
import json
import logging
import asyncio
import re
from typing import List, Dict, Any, Optional

import fitz  # PyMuPDF
from tenacity import retry, stop_after_attempt, wait_exponential

try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
except ImportError:
    from langchain.text_splitter import RecursiveCharacterTextSplitter

from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client
from services.llm_service import get_embedding, chat_completion, summarize_text
from utils.extractors import extract_docx_content, extract_pptx_content, extract_csv_excel_content

# Setup Logger
logger = logging.getLogger(__name__)

# =========================================================
# 🔧 CONFIG FROM ENTERPRISE SCRIPT
# =========================================================
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
MAX_CONCURRENT_TASKS = 5

ENTITY_PROMPT = """
Extract entities and relationships from the text below.
Return ONLY valid, parseable JSON. 
Do not include markdown formatting (like ```json), explanations, or conversational filler.

Format:
{{
  "entities": [{{"type": "...", "name": "..."}}],
  "relations": [{{"source": "...", "relation": "...", "target": "..."}}]
}}

Text:
{chunk}
"""

GLOBAL_SUMMARY_PROMPT = """
Create:
1. Global summary
2. 5 thematic clusters (label + description)
Return JSON.
Content:
{content}
"""

MINDMAP_PROMPT = """
You are a knowledge extraction engine.

From the given text:
1. Identify hierarchical sections and subsections
2. Extract key concepts (short noun phrases)
3. Identify relationships between concepts
4. Output STRICT JSON

JSON format:
{{
  "sections": [
    {{
      "title": "...",
      "concepts": [
        {{
          "name": "...",
          "description": "...",
          "related_to": ["Concept A", "Concept B"]
        }}
      ],
      "subsections": []
    }}
  ]
}}
Text:
{content}
"""

# Text Splitter
splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    separators=["\n## ", "\n### ", "\n• ", "\n", ". ", " "]
)

class UniversalIngestor:
    """
    Handles robust ingestion using the Logic from enterprise_ingestion.py.
    Flow: Register -> Extract -> Semantic Chunking -> LLM (Entities/Relations) -> Graph + Vector.
    """

    def __init__(self, bu_id: str, doc_id: str, filename: str):
        self.bu_id = bu_id
        self.doc_id = doc_id
        self.filename = filename
        
    async def ingest_file(self, file_bytes: bytes):
        """
        Main entry point.
        """
        filename_lower = self.filename.lower()
        
        # 1. Register Document in Postgres (CRITICAL for valid UI listing)
        yield {"step": "init", "message": f"Registering document {self.filename}..."}
        if not self._register_document():
            yield {"step": "skipped", "message": f"Document {self.filename} already exists."}
            return

        try:
            # 2. Extract Text (Using robust extractors from original service)
            yield {"step": "extraction", "message": f"Extracting content from {self.filename}..."}
            
            full_text = ""
            if filename_lower.endswith('.pdf'):
                full_text = self._extract_pdf_text_only(file_bytes)
            elif filename_lower.endswith('.docx'):
                full_text = extract_docx_content(file_bytes)
            elif filename_lower.endswith(('.pptx', '.ppt')):
                full_text = extract_pptx_content(file_bytes)
            elif filename_lower.endswith(('.xlsx', '.xls', '.csv')):
                full_text = extract_csv_excel_content(file_bytes, self.filename)
            elif filename_lower.endswith('.json'):
                full_text = self._extract_json_content(file_bytes)
            else:
                full_text = file_bytes.decode('utf-8', errors='ignore')

            # 2a. Export Extracted Text
            yield {"step": "export", "message": "Exporting extracted text to file..."}
            await self._export_text_file(full_text)

            # 2b. Generate MindMap JSON (Parallel-ish)
            yield {"step": "mindmap", "message": "Generating hierarchical MindMap JSON..."}
            # We run this conceptually in parallel but await it here to ensure completion before 'Completed' status
            # For true parallelism we'd background it, but for reliability we await.
            await self._generate_mindmap_json(full_text)

            if not full_text.strip():
                 raise ValueError("No text extracted from document.")

            # 3. Semantic Chunking
            chunks = splitter.split_text(full_text)
            total_chunks = len(chunks)
            yield {"step": "chunking", "message": f"Split into {total_chunks} semantic chunks."}

            # 4. Processing Loop (Concurrent)
            yield {"step": "processing", "message": f"Processing {total_chunks} chunks (Entity Extraction + Vector)..."}
            
            # Ensure Constraints exist and Graph Document Node
            self._ensure_neo4j_constraints()
            self._create_graph_document_node()

            # Processing chunks...
            completed_count = 0
            block_size = MAX_CONCURRENT_TASKS
            
            for i in range(0, total_chunks, block_size):
                 batch = chunks[i : i + block_size]
                 batch_tasks = [self._process_single_chunk(i + j, c) for j, c in enumerate(batch)]
                 await asyncio.gather(*batch_tasks)
                 completed_count += len(batch)
                 yield {"step": "processing", "message": f"Processed {completed_count}/{total_chunks} chunks...", "processed": completed_count, "total": total_chunks}

            # 5. Global Summary
            yield {"step": "summarizing", "message": "Generating global document summary..."}
            await self._generate_global_summary(full_text)

            # 6. Finalize
            self._update_document_status('COMPLETED')
            yield {"step": "completed", "message": "Ingestion complete."}

        except Exception as e:
            logger.error(f"Ingestion failed: {e}")
            self._update_document_status('FAILED', str(e))
            yield {"step": "failed", "message": f"Error: {str(e)}"}
            raise e

    # =========================================================
    # 📄 EXTRACTION HELPERS
    # =========================================================
    def _extract_json_content(self, file_bytes: bytes) -> str:
        """
        Parses JSON and converts it to a formatted string for embedding.
        """
        try:
            data = json.loads(file_bytes.decode('utf-8'))
            # Convert to pretty-printed string for better semantic chunking
            return json.dumps(data, indent=2)
        except Exception:
            # Fallback if not valid JSON
            return file_bytes.decode('utf-8', errors='ignore')

    def _extract_pdf_text_only(self, file_bytes: bytes) -> str:
        text_parts = []
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            for page in doc:
                text_parts.append(page.get_text())
        return "\n\n".join(text_parts)

    def _extract_json_with_regex(self, text: str) -> str:
        """Helper to strict parse JSON from LLM output"""
        text = text.strip()
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            return match.group(0)
        return text

    # =========================================================
    # ⚙️ CORE LOGIC (Matching enterprise_ingestion.py)
    # =========================================================
    
    @retry(stop=stop_after_attempt(3), wait=wait_exponential())
    async def _process_single_chunk(self, index: int, chunk_text: str):
        """
        Enrich, Embed, Write to PG and Neo4j
        """
        # 1. Embed
        embedding_resp = await asyncio.to_thread(get_embedding, chunk_text)
        # Handle cases where embedding might be list of lists or single list
        if isinstance(embedding_resp, list) and len(embedding_resp) > 0 and isinstance(embedding_resp[0], list):
             embedding = embedding_resp[0]
        else:
             embedding = embedding_resp

        # 2. Summarize Chunk
        # Using chat_completion directly for speed
        summary_prompt = f"Summarize clearly in one sentence:\n{chunk_text}"
        summary = await asyncio.to_thread(chat_completion, [{"role": "user", "content": summary_prompt}])
        if isinstance(summary, dict): summary = summary.get("content", "")

        # 3. Entity Extraction
        entity_raw_resp = await asyncio.to_thread(chat_completion, [{"role": "user", "content": ENTITY_PROMPT.format(chunk=chunk_text)}])
        entity_raw = entity_raw_resp.get("content", "") if isinstance(entity_raw_resp, dict) else entity_raw_resp
        
        # Clean JSON
        cleaned_json_str = self._extract_json_with_regex(entity_raw)
        try:
            entity_json = json.loads(cleaned_json_str)
        except Exception:
            entity_json = {"entities": [], "relations": []}

        chunk_uuid = str(uuid.uuid4())
        
        # 4. Write to Postgres (document_chunks)
        metadata = {
            "file_name": self.filename,
            "chunk_index": index,
            "summary": summary,
            "chunk_id": chunk_uuid
        }
        
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                INSERT INTO document_chunks
                (id, bu_id, doc_id, title, content, metadata, embedding, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                ON CONFLICT (id) DO NOTHING
                """, (
                    chunk_uuid,
                    self.bu_id,
                    self.doc_id,
                    f"{self.filename} - Chunk {index}",
                    chunk_text,
                    json.dumps(metadata),
                    embedding
                ))
                conn.commit()
        finally:
            conn.close()

        # 5. Write to Neo4j (Graph)
        self._write_chunk_graph(
            index, 
            chunk_uuid, 
            chunk_text, 
            entity_json.get("entities", []), 
            entity_json.get("relations", [])
        )

    def _write_chunk_graph(self, index: int, chunk_id: str, text: str, entities: list, relations: list):
        # Determine "Page" loosely based on index if exact page tracking is lost in semantic split
        # or we just map everything to the Doc. enterprise_ingestion uses 'page' from partition. 
        # Here we approximate or just link to Doc. 
        # Let's link Chunk directly to Doc for simplicity, or dummy page.
        
        query = """
        MATCH (d:Document {id: $doc_id})
        MERGE (c:Chunk {id: $chunk_id})
        SET c.text = $text, c.index = $index
        MERGE (d)-[:CONTAINS]->(c)
        """
        
        neo4j_client.query(query, {
            "doc_id": self.doc_id,
            "chunk_id": chunk_id,
            "text": text,
            "index": index
        })

        # Entities & Relations
        # Can't comfortably put all loop logic in one query string call easily with the client helper
        # So we run queries for entities
        with neo4j_client.driver.session() as s:
            for e in entities:
                s.run("""
                MERGE (e:Entity {name: $name, type: $type})
                SET e.name_lc = toLower($name), e.type_lc = toLower($type)
                WITH e
                MATCH (c:Chunk {id: $chunk_id})
                MERGE (c)-[:MENTIONS]->(e)
                """, {"name": e.get("name", "Unknown"), "type": e.get("type", "Unknown"), "chunk_id": chunk_id})

            for r in relations:
                # Basic relation handling
                s.run("""
                MATCH (a:Entity {name: $src})
                MATCH (b:Entity {name: $tgt})
                MERGE (a)-[:RELATES_TO {type: $rel}]->(b)
                """, {"src": r.get("source"), "tgt": r.get("target"), "rel": r.get("relation", "RELATED")})

    # =========================================================
    # ➕ NEW HELPER METHODS (Migration & Enhancement)
    # =========================================================

    def _ensure_neo4j_constraints(self):
        # Create Constraints
        try:
             neo4j_client.query("CREATE CONSTRAINT IF NOT EXISTS FOR (e:Entity) REQUIRE e.name IS UNIQUE")
             neo4j_client.query("CREATE CONSTRAINT IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE")
             neo4j_client.query("CREATE CONSTRAINT IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE")
        except Exception as e:
             logger.warning(f"Constraint creation warning: {e}")

    def _create_graph_document_node(self):
        query = """
        MERGE (d:Document {id: $doc_id})
        SET d.filename = $filename, 
            d.created_at = datetime(), 
            d.status = 'PROCESSING'
        """
        neo4j_client.query(query, {"doc_id": self.doc_id, "filename": self.filename})

    async def _export_text_file(self, full_text: str):
        """Exports the extracted text to a .txt file."""
        try:
            output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "extracted_data")
            os.makedirs(output_dir, exist_ok=True)
            
            # Use original filename with .txt extension
            base_name = os.path.basename(self.filename)
            txt_filename = f"{base_name}.txt"
            output_path = os.path.join(output_dir, txt_filename)
            
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(full_text)
            
            logger.info(f"Exported text to {output_path}")
        except Exception as e:
            logger.error(f"Failed to export extracted text: {e}")

    async def _generate_mindmap_json(self, full_text: str):
        """Generates a hierarchical JSON for MindMap from the full text."""
        try:
            from services.llm_service import chat_completion
            from json_utils import extract_json_from_text
            
            output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mindmap_json")
            os.makedirs(output_dir, exist_ok=True)
            
            # Truncate text if too long for one prompt (e.g., 50k chars -> ~12k tokens)
            # We assume the model can handle this window (e.g. Gemini 1.5, GPT-4o)
            prompt_content = full_text[:50000]
            
            messages = [
                {"role": "system", "content": "You are a helpful AI that extracts structured knowledge."},
                {"role": "user", "content": MINDMAP_PROMPT.format(content=prompt_content)}
            ]
            
            logger.info(f"Generating MindMap JSON for {self.filename}...")
            
            # Run in thread to avoid blocking loop
            response = await asyncio.to_thread(chat_completion, messages)
            logger.info(f"LLM Response received. Type: {type(response)}")

            if isinstance(response, dict):
                 content = response.get("content", "")
            else:
                 content = response
            
            logger.info(f"Extracted content length: {len(str(content))}")

            # extract JSON
            json_data = extract_json_from_text(content)
            logger.info(f"Extracted JSON candidate length: {len(str(json_data))}")
            
            if not json_data:
                logger.warning("MindMap JSON generation returned empty or invalid JSON")
                # Create a placeholder structure so UI doesn't break if it expects a file
                json_data = {
                    "sections": [], 
                    "error": "Failed to generate valid JSON from content."
                }
            else:
                try:
                    # Clean/Parse again to ensure it's dict
                    if isinstance(json_data, str):
                        logger.info("Attempting json.loads...")
                        json_data = json.loads(json_data)
                        logger.info("json.loads successful")
                except Exception as parse_err:
                    logger.warning(f"json.loads failed: {parse_err}. Proceeding with raw string/data.")
                    pass

            # Save to file
            base_name = os.path.basename(self.filename)
            json_filename = f"{base_name}_mindmap.json"
            output_path = os.path.join(output_dir, json_filename)
            
            logger.info(f"Writing to {output_path}...")
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(json_data, f, indent=2)
                
            logger.info(f"Saved MindMap JSON to {output_path}")
            
        except Exception as e:
            logger.error(f"Failed to generate MindMap JSON: {e} | Type: {type(e)}")
            import traceback
            logger.error(traceback.format_exc())

    async def _generate_global_summary(self, full_text: str):
        # Truncate to fit context
        truncated_text = full_text[:12000]
        resp = await asyncio.to_thread(chat_completion, [{"role": "user", "content": GLOBAL_SUMMARY_PROMPT.format(content=truncated_text)}])
        raw_res = resp.get("content", "") if isinstance(resp, dict) else resp
        
        cleaned = self._extract_json_with_regex(raw_res)
        try:
            summary_data = json.loads(cleaned)
        except:
            return # Silent fail on summary

        global_summary = summary_data.get("global_summary", "")
        themes = summary_data.get("themes", [])

        # Write to Neo4j
        neo4j_client.query("""
            MATCH (d:Document {id: $doc_id})
            MERGE (s:Summary {text: $text})
            MERGE (d)-[:HAS_SUMMARY]->(s)
        """, {"doc_id": self.doc_id, "text": global_summary})
        
        for t in themes:
            neo4j_client.query("""
                MATCH (d:Document {id: $doc_id})
                MERGE (th:Theme {name: $name})
                SET th.description = $desc
                MERGE (d)-[:HAS_THEME]->(th)
            """, {"doc_id": self.doc_id, "name": t.get("name", ""), "desc": t.get("description", "")})

    # =========================================================
    # 🗄️ DATABASE HELPERS
    # =========================================================

    def _register_document(self) -> bool:
        """Registers in Postgres 'documents' table."""
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT 1 FROM documents WHERE bu_id = %s AND filename = %s", (self.bu_id, self.filename))
            if cur.fetchone():
                return False
            cur.execute("""
                INSERT INTO documents (id, bu_id, filename, status, created_at)
                VALUES (%s, %s, %s, 'PROCESSING', CURRENT_TIMESTAMP)
            """, (self.doc_id, self.bu_id, self.filename))
            conn.commit()
            return True
        finally:
            cur.close()
            conn.close()

    def _update_document_status(self, status: str, error: str = None):
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("""
                UPDATE documents 
                SET status = %s, error_message = %s, updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
            """, (status, error, self.doc_id))
            conn.commit()
        finally:
            cur.close()
            conn.close()

    def _ensure_neo4j_constraints(self):
        # Basic uniqueness constraints
        queries = [
            "CREATE CONSTRAINT entity_unique IF NOT EXISTS FOR (e:Entity) REQUIRE (e.name, e.type) IS UNIQUE",
            "CREATE CONSTRAINT document_unique IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
            "CREATE CONSTRAINT chunk_unique IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE"
        ]
        for q in queries:
            try:
                neo4j_client.query(q)
            except Exception:
                pass 

    def _create_graph_document_node(self):
         neo4j_client.query("""
            MERGE (b:BusinessUnit {id: $bu_id})
            MERGE (d:Document {id: $doc_id})
            SET d.filename = $filename, d.status = 'PROCESSING', d.created_at = datetime()
            MERGE (d)-[:BELONGS_TO]->(b)
        """, {"bu_id": self.bu_id, "doc_id": self.doc_id, "filename": self.filename})
