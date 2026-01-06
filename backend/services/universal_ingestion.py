
import os
import uuid
import json
import logging
import io
import fitz  # PyMuPDF
# import pdfplumber # Optional for better table extraction if needed
from typing import List, Dict, Any, Optional

from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client
from services.llm_service import get_embedding, extract_entities, analyze_image, summarize_text
from utils.extractors import extract_docx_content, extract_pptx_content, extract_csv_excel_content

logger = logging.getLogger(__name__)

class UniversalIngestor:
    """
    Handles robust ingestion for various file formats, creating a rich Graph + Vector representation.
    Graph Schema: Document -> Page -> [TextBlock, Figure, Table] -> QA_Triple
    """

    def __init__(self, bu_id: str, doc_id: str, filename: str):
        self.bu_id = bu_id
        self.doc_id = doc_id
        self.filename = filename
        self.assets_dir = f"assets/{doc_id}" # Placeholder for where to store images if needed locally, or just keep in memory for now.
        os.makedirs(self.assets_dir, exist_ok=True)

    async def ingest_file(self, file_bytes: bytes):
        """
        Main entry point. extracts content, enriches it, and stores it.
        Yields progress updates.
        """
        filename_lower = self.filename.lower()
        extracted_pages = []

        # 1. Register Document in Postgres
        yield {"step": "init", "message": f"Registering document {self.filename}..."}
        if not self._register_document():
             yield {"step": "skipped", "message": f"Document {self.filename} already exists."}
             return

        try:
            # 2. Extraction (Structured)
            yield {"step": "extraction", "message": f"Extracting structured content from {self.filename}..."}
            
            if filename_lower.endswith('.pdf'):
                extracted_pages = self._extract_pdf(file_bytes)
            elif filename_lower.endswith('.docx'):
                extracted_pages = self._extract_docx(file_bytes)
            elif filename_lower.endswith('.pptx') or filename_lower.endswith('.ppt'):
                extracted_pages = self._extract_pptx(file_bytes)
            elif filename_lower.endswith(('.xlsx', '.xls', '.csv')):
                extracted_pages = self._extract_spreadsheet(file_bytes)
            else:
                # Fallback for text
                text = file_bytes.decode('utf-8', errors='ignore')
                extracted_pages = [{"page_number": 1, "text_blocks": [{"text": text}], "figures": [], "tables": []}]

            total_pages = len(extracted_pages)
            yield {"step": "extraction", "message": f"Extracted {total_pages} pages."}

            # 3. Enrichment & Ingestion Loop
            for i, page in enumerate(extracted_pages):
                page_num = page["page_number"]
                yield {"step": "processing", "message": f"Processing Page {page_num}/{total_pages} (Enrichment + Graph + Vector)...", "processed": i, "total": total_pages}
                
                # Enrich Page
                enriched_page = await self._enrich_page(page)
                
                # Init Graph Document Node (once)
                if i == 0:
                     try:
                        self._create_graph_document()
                     except Exception as e:
                        logger.error(f"Graph Doc Creation Failed: {e}")
                
                # Ingest to Graph (Neo4j)
                try:
                    self._ingest_page_to_graph(enriched_page)
                except Exception as e:
                    logger.error(f"Neo4j Ingestion Error on page {page_num}: {e}")
                    # Allow continuing to vector store even if graph fails
                
                # Ingest to Vector (Postgres)
                self._ingest_page_to_vector(enriched_page)

            # 4. Finalize Document Node
            self._finalize_document_node(total_pages)
            yield {"step": "completed", "message": "Ingestion complete."}
            
        except Exception as e:
            logger.error(f"Ingestion failed: {e}")
            self._update_document_status('FAILED', str(e))
            yield {"step": "failed", "message": f"Error: {str(e)}"}
            raise e

    def _create_graph_document(self):
        try:
             neo4j_client.query("""
                MERGE (b:BusinessUnit {id: $bu_id})
                MERGE (d:Document {id: $doc_id})
                SET d.filename = $filename, d.status = 'PROCESSING', d.created_at = datetime()
                MERGE (d)-[:BELONGS_TO]->(b)
            """, {"bu_id": self.bu_id, "doc_id": self.doc_id, "filename": self.filename})
        except Exception as e:
             logger.error(f"Failed to create Document node in Neo4j: {e}")
             # We want to fail early if we can't create the root node? Or optional?
             raise e

    def _register_document(self) -> bool:
        """Registers the document in the Postgres `documents` table."""
        # Check if exists (simple check by filename + bu_id for now, ideally hash)
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            # Check existence
            cur.execute("SELECT 1 FROM documents WHERE bu_id = %s AND filename = %s", (self.bu_id, self.filename))
            if cur.fetchone():
                return False # Already exists

            # Insert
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

    def _extract_pdf(self, file_bytes: bytes) -> List[Dict]:
        """
        Uses PyMuPDF to extract text, images, and basic tables.
        """
        pages_data = []
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            for page_index in range(len(doc)):
                page = doc.load_page(page_index)
                page_num = page_index + 1
                
                # Extract Text
                text = page.get_text("text")  # blocks can be better for structure
                
                # Extract Images
                images = []
                image_list = page.get_images(full=True)
                for img_idx, img in enumerate(image_list):
                    xref = img[0]
                    base_image = doc.extract_image(xref)
                    image_bytes = base_image["image"]
                    ext = base_image["ext"]
                    # Save to assets or keep in memory for analysis
                    # image_path = os.path.join(self.assets_dir, f"p{page_num}_img{img_idx}.{ext}")
                    # with open(image_path, "wb") as f:
                    #     f.write(image_bytes)
                    
                    images.append({
                        "id": f"p{page_num}_img{img_idx}",
                        "bytes": image_bytes, # Passing bytes directly for now
                        "ext": ext,
                        "page_number": page_num
                    })

                # Simple Table Detection (Placeholder - real logic needs pdfplumber or Camelot)
                tables = []
                # To do: integration with extraction libraries if needed. 
                
                pages_data.append({
                    "page_number": page_num,
                    "text_blocks": [{"text": text}] if text.strip() else [],
                    "figures": images,
                    "tables": tables
                })
        return pages_data

    def _extract_docx(self, file_bytes: bytes) -> List[Dict]:
        # Reuse existing logic but wrap in page structure (DOCX doesn't have strict pages, so we treat as Page 1 or split by sections)
        text = extract_docx_content(file_bytes)
        return [{"page_number": 1, "text_blocks": [{"text": text}], "figures": [], "tables": []}]

    def _extract_pptx(self, file_bytes: bytes) -> List[Dict]:
        text = extract_pptx_content(file_bytes)
        return [{"page_number": 1, "text_blocks": [{"text": text}], "figures": [], "tables": []}]
        
    def _extract_spreadsheet(self, file_bytes: bytes) -> List[Dict]:
        text = extract_csv_excel_content(file_bytes, self.filename)
        # Treat entire sheet as a table or text
        return [{"page_number": 1, "text_blocks": [], "figures": [], "tables": [{"text": text}]}]

    async def _enrich_page(self, page: Dict) -> Dict:
        """
        Runs LLM tasks: Summarization, Vision.
        """
        # Summarize Text Blocks
        for tb in page["text_blocks"]:
            if len(tb["text"]) > 200:
                tb["summary"] = summarize_text(tb["text"])
            else:
                tb["summary"] = tb["text"]

        # Vision for Figures
        for fig in page["figures"]:
             # Placeholder: In real app, we send fig['bytes'] to Vision API
             # fig["description"] = analyze_image(fig['bytes'])
             fig["description"] = f"Image on page {page['page_number']}. (Vision analysis disabled)"
             
        # Processing Tables
        for table in page["tables"]:
            table_text = table.get("text", "")
            if table_text:
                table["summary"] = summarize_text(table_text)
        
        return page

    def _ingest_page_to_graph(self, page: Dict):
        query_statements = []
        params = {"bu_id": self.bu_id, "doc_id": self.doc_id, "page_num": page["page_number"]}
        
        # Merge Page Node
        neo4j_client.query("""
            MATCH (d:Document {id: $doc_id})
            MERGE (p:Page {doc_id: $doc_id, page_number: $page_num})
            MERGE (d)-[:HAS_PAGE]->(p)
        """, params)

        # Text Blocks
        for i, tb in enumerate(page["text_blocks"]):
            neo4j_client.query("""
                MATCH (p:Page {doc_id: $doc_id, page_number: $page_num})
                MERGE (t:TextBlock {id: $tb_id})
                SET t.text_summary = $summary
                MERGE (p)-[:HAS_TEXT_BLOCK]->(t)
            """, {**params, "tb_id": f"{self.doc_id}_p{page['page_number']}_tb{i}", "summary": tb.get("summary", "")})

        # Figures
        for fig in page["figures"]:
            fig_id = f"{self.doc_id}_{fig['id']}"
            neo4j_client.query("""
                MATCH (p:Page {doc_id: $doc_id, page_number: $page_num})
                MERGE (f:Figure {id: $fig_id})
                SET f.description = $desc
                MERGE (p)-[:HAS_FIGURE]->(f)
            """, {**params, "fig_id": fig_id, "desc": fig.get("description", "")})
            
        # Tables (Similar logic)
        for i, table in enumerate(page["tables"]):
            table_id = f"{self.doc_id}_p{page['page_number']}_tab{i}"
            neo4j_client.query("""
                MATCH (p:Page {doc_id: $doc_id, page_number: $page_num})
                MERGE (t:Table {id: $table_id})
                SET t.summary = $summary
                MERGE (p)-[:HAS_TABLE]->(t)
            """, {**params, "table_id": table_id, "summary": table.get("summary", "")})

    def _ingest_page_to_vector(self, page: Dict):
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Flatten content for vector search
        chunks_to_insert = []
        
        # Text Blocks
        for tb in page["text_blocks"]:
            chunks_to_insert.append({"content": tb["text"], "meta": "text"})

        # Figures (Description)
        for fig in page["figures"]:
            desc = f"Figure on Page {page['page_number']}: {fig.get('description', '')}"
            chunks_to_insert.append({"content": desc, "meta": "figure"})
            
        # Tables
        for table in page["tables"]:
            # Index summary or full text
            content = table.get("text") or table.get("summary", "")
            chunks_to_insert.append({"content": f"Table on Page {page['page_number']}: {content}", "meta": "table"})
            
        for chunk in chunks_to_insert:
            if not chunk["content"].strip():
                continue
            vector = get_embedding(chunk["content"])
            cur.execute("""
                INSERT INTO document_chunks (bu_id, doc_id, title, content, embedding)
                VALUES (%s, %s, %s, %s, %s)
            """, (self.bu_id, self.doc_id, f"{self.filename} - Page {page['page_number']} ({chunk['meta']})", chunk["content"], vector))
        
        conn.commit()
        cur.close()
        conn.close()

    def _finalize_document_node(self, total_pages: int):
        # Update Neo4j
        try:
            neo4j_client.query("""
                MATCH (d:Document {id: $doc_id})
                SET d.total_pages = $total_pages, d.status = 'COMPLETED'
            """, {"doc_id": self.doc_id, "total_pages": total_pages})
        except Exception as e:
            logger.error(f"Failed to finalize Neo4j node: {e}")

        # Update Postgres
        self._update_document_status('COMPLETED')
