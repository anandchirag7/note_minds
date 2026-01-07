"""
Enterprise Knowledge Base – Unified Ingestion Script
Author: Senior AI Solutions Architect
Supports: PDF, DOCX, PPTX, XLSX, CSV, TSV, TXT, PNG, JPEG, TIFF
Targets: pgvector (Postgres) + Neo4j (on-prem)
"""

import os
import uuid
import json
import asyncio
import hashlib
import logging
from datetime import datetime
from typing import Dict, List

import psycopg2
from neo4j import GraphDatabase
from tenacity import retry, stop_after_attempt, wait_exponential
try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
except ImportError:
    from langchain.text_splitter import RecursiveCharacterTextSplitter

import argparse
from unstructured.partition.auto import partition

# Internal Services
from services import llm_service
from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client

# =========================================================
# 🔧 GLOBAL CONFIG (TOGGLES)
# =========================================================

# --- Embedding Model Tunables ---
CHUNK_SIZE = 1000          # change per embedding model
CHUNK_OVERLAP = 150        # overlap tuned for semantic continuity

# --- Table Handling ---
TABLE_OUTPUT_MODE = "html"     # "html" | "text"

# --- Vision Handling ---
FORCE_VISION_PDF_CONFIDENCE = 0.6   # below this → Vision-only mode
VISION_ENABLED = True

# --- Async Controls ---
MAX_CONCURRENT_TASKS = 5 # Reduced for safety with sync calls

# =========================================================
# 🪵 LOGGING
# =========================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
log = logging.getLogger("INGEST")

# =========================================================
# 🤖 LLM PROVIDER ADAPTER
# =========================================================

class InternalLLMProvider:
    async def embed(self, texts: List[str]) -> List[List[float]]:
        # Run sync function in thread
        chunks_embeddings = []
        for text in texts:
             emb = await asyncio.to_thread(llm_service.get_embedding, text)
             chunks_embeddings.append(emb)
        return chunks_embeddings

    async def infer(self, prompt: str, vision=False, image=None) -> str:
        if vision and image:
            # Using the analyze_image placeholder or implementation
            # image is expected to be bytes or base64? 
            # The calling code passes 'img' from 'parsed_doc["images"]'.
            # We assume it's bytes or path. wrapper might need adjustment.
            # providing text description for now.
            return await asyncio.to_thread(llm_service.analyze_image, image, prompt)
        
        # Text inference
        messages = [{"role": "user", "content": prompt}]
        return await asyncio.to_thread(llm_service.chat_completion, messages)

# =========================================================
# ✂️ CHUNKER
# =========================================================

splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    separators=["\n## ", "\n### ", "\n• ", "\n", ". ", " "]
)

# =========================================================
# 🧠 PROMPTS
# =========================================================

import re

# ... existing code ...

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

VISION_SUMMARY_PROMPT = """
Describe this diagram/chart clearly for a non-technical reader.
"""

# =========================================================
# 🗄️ DATABASE CLIENTS
# =========================================================

class PostgresWriter:
    def __init__(self):
        self.conn = get_db_connection()

    def write_chunk(self, row: tuple):
        # row expects: (id, file_name, page_number, chunk_id, content, summary, embedding, category, created_at)
        # We need to map this to 'document_chunks' table:
        # id (uuid), bu_id, doc_id, title, content, metadata, embedding, created_at
        
        (row_id, file_name, page_number, chunk_id, content, summary, embedding, category, created_at) = row
        
        # metadata json
        meta = {
            "file_name": file_name,
            "page_number": page_number,
            "chunk_id": chunk_id,
            "summary": summary,
            "category": category
        }
        
        with self.conn.cursor() as cur:
            cur.execute("""
            INSERT INTO document_chunks
            (id, bu_id, doc_id, title, content, metadata, embedding, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
            """, (
                row_id,
                "enterprise_default", # Default BU ID
                chunk_id, # Using chunk_id as doc_id ref? Or should we pass a doc_uuid? 
                          # The calling code generates 'chunk_id' per chunk. 
                          # 'doc_meta["doc_id"]' is the parent doc id.
                          # Let's use row_id as PK, and doc_meta["doc_id"] as doc_id.
                          # Wait, write_chunk doesn't receive doc_id directly in the tuple?
                          # Ah, 'chunk_id' in the tuple is the 'chunk_id'.
                          # Let's adjust the tuple unpacking or the data passed.
                          # The caller passes:
                          # (uuid, file_name, page, chunk_id, content, summary, emb, cat, time)
                          # We are missing the parent Doc ID in the tuple.
                          # I will adjust process_chunk to pass it.
                file_name,
                content,
                json.dumps(meta),
                embedding,
                created_at
            ))
        self.conn.commit()
    
    def write_chunk_v2(self, chunk_uuid, doc_id, content, embedding, metadata):
        with self.conn.cursor() as cur:
            cur.execute("""
            INSERT INTO document_chunks
            (id, bu_id, doc_id, title, content, metadata, embedding, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (id) DO NOTHING
            """, (
                chunk_uuid,
                "enterprise_default",
                doc_id,
                metadata.get("file_name", "unknown"),
                content,
                json.dumps(metadata),
                embedding
            ))
        self.conn.commit()

class Neo4jWriter:
    def __init__(self):
        self.driver = neo4j_client.driver

    # def write_chunk_graph(
    #     self,
    #     doc_id: str,
    #     page: int,
    #     chunk_id: str,
    #     text: str,
    #     entities: List[Dict],
    #     relations: List[Dict]
    # ):
    #     with self.driver.session() as s:
    #         s.run("""
    #         MERGE (d:Document {id:$doc})
    #         MERGE (p:Page {number:$page, doc:$doc})
    #         MERGE (c:Chunk {id:$cid})
    #         SET c.text=$text
    #         MERGE (d)-[:CONTAINS]->(p)
    #         MERGE (p)-[:CONTAINS]->(c)
    #         """, doc=doc_id, page=page, cid=chunk_id, text=text)

    #         for e in entities:
    #             if "name" in e and "type" in e:
    #                 s.run("""
    #                 MERGE (e:Entity {name:$name, type:$type})
    #                 MERGE (c)-[:MENTIONS]->(e)
    #                 """, name=e["name"], type=e["type"])

    #         for r in relations:
    #              if "source" in r and "target" in r and "relation" in r:
    #                 s.run("""
    #                 MATCH (a:Entity {name:$src})
    #                 MATCH (b:Entity {name:$tgt})
    #                 MERGE (a)-[:RELATES_TO {type:$rel}]->(b)
    #                 """, src=r["source"], tgt=r["target"], rel=r["relation"])

    def write_chunk_graph(
    self,
    doc_id: str,
    page: int,
    chunk_id: str,
    text: str,
    entities: list,
    relations: list):
        with self.driver.session() as s:
            # ---- Document hierarchy ----
            s.run("""
            MERGE (d:Document {id:$doc})
            MERGE (p:Page {number:$page, doc:$doc})
            MERGE (c:Chunk {id:$cid})
            SET c.text = $text
            MERGE (d)-[:CONTAINS]->(p)
            MERGE (p)-[:CONTAINS]->(c)
            """, doc=doc_id, page=page, cid=chunk_id, text=text)

            # ---- Entities ----
            for e in entities:
                s.run("""
                MERGE (e:Entity {name:$name, type:$type})
                SET e.name_lc = toLower($name), e.type_lc = toLower($type)
                """, name=e["name"], type=e["type"])

                # Link chunk → entity (traceability)
                s.run("""
                MATCH (c:Chunk {id:$cid})
                MATCH (e:Entity {name:$name, type:$type})
                MERGE (c)-[:MENTIONS]->(e)
                """, cid=chunk_id, name=e["name"], type=e["type"])

            # ---- Canonical parameter graph ----
            for r in relations:
                if r["relation"] == "HAS_PARAMETER":
                    s.run("""
                    MATCH (prod:Entity {name:$src, type:"PRODUCT"})
                    MATCH (param:Entity {name:$tgt, type:"PARAMETER"})
                    MERGE (prod)-[:HAS_PARAMETER]->(param)
                    """, src=r["source"], tgt=r["target"])

                elif r["relation"] == "HAS_VALUE":
                    s.run("""
                    MATCH (param:Entity {name:$src, type:"PARAMETER"})
                    MATCH (val:Entity {name:$tgt, type:"VALUE"})
                    MERGE (param)-[:HAS_VALUE]->(val)
                    """, src=r["source"], tgt=r["target"])

                else:
                    # fallback semantic relation
                    s.run("""
                    MATCH (a:Entity {name:$src})
                    MATCH (b:Entity {name:$tgt})
                    MERGE (a)-[:RELATES_TO {type:$rel}]->(b)
                    """,
                    src=r["source"],
                    tgt=r["target"],
                    rel=r["relation"])

    def ensure_neo4j_constraints(self):
        """
        Ensures all required Neo4j constraints exist.
        Safe to call multiple times.
        Must be called ONCE per document ingestion.
        """
        constraints = [
            """
            CREATE CONSTRAINT entity_unique IF NOT EXISTS
            FOR (e:Entity)
            REQUIRE (e.name, e.type) IS UNIQUE
            """,
            """
            CREATE CONSTRAINT document_unique IF NOT EXISTS
            FOR (d:Document)
            REQUIRE d.id IS UNIQUE
            """,
            """
            CREATE CONSTRAINT chunk_unique IF NOT EXISTS
            FOR (c:Chunk)
            REQUIRE c.id IS UNIQUE
            """,
            """
            CREATE CONSTRAINT page_unique IF NOT EXISTS
            FOR (p:Page)
            REQUIRE (p.doc, p.number) IS UNIQUE
            """,
            """
            CREATE CONSTRAINT theme_unique IF NOT EXISTS
            FOR (t:Theme)
            REQUIRE t.name IS UNIQUE
            """,
            """
            CREATE CONSTRAINT summary_unique IF NOT EXISTS
            FOR (s:Summary)
            REQUIRE s.text IS UNIQUE
            """,
            """CREATE INDEX entity_name IF NOT EXISTS
            FOR (e:Entity)
            ON (e.name)
            """
        ]

        # driver = GraphDatabase.driver(
        #     NEO4J_URI,
        #     auth=(NEO4J_USER, NEO4J_PASS)
        # )

        with self.driver.session() as session:
            for c in constraints:
                session.run(c)

        # Do not close the driver here as it is shared
        # self.driver.close()

# =========================================================
# 📄 PARSING (ABSTRACTED)
# =========================================================

def detect_pdf_confidence(parsed_text: str) -> float:
    """Simple heuristic confidence score"""
    if not parsed_text.strip():
        return 0.0
    ratio = len(parsed_text) / max(len(parsed_text.split()), 1)
    return min(1.0, ratio / 5)

def normalize_table(table) -> str:
    if TABLE_OUTPUT_MODE == "html":
        return table.to_html(index=False)
    else:
        return table.to_string(index=False)

# =========================================================
# ⚙️ CORE PROCESSING
# =========================================================

@retry(stop=stop_after_attempt(3), wait=wait_exponential())
async def process_chunk(
    llm: InternalLLMProvider,
    pg: PostgresWriter,
    neo: Neo4jWriter,
    doc_meta: Dict,
    page: int,
    chunk: str
):
    embedding = await llm.embed([chunk])
    summary = await llm.infer(f"Summarize clearly:\n{chunk}")

    entity_raw = await llm.infer(
        ENTITY_PROMPT.format(chunk=chunk)
    )
    # Clean potential markdown
    # Clean potential markdown and extract JSON
    cleaned_raw = entity_raw.strip()
    
    # improved regex extraction
    json_match = re.search(r'\{.*\}', cleaned_raw, re.DOTALL)
    if json_match:
        cleaned_raw = json_match.group(0)
    
    try:
        entity_json = json.loads(cleaned_raw)
    except Exception as e:
        log.error(f"Failed to parse entity JSON: {e}")
        log.error(f"Raw output: {entity_raw}")
        # Fallback if LLM returns text instead of strict JSON
        entity_json = {"entities": [], "relations": []}

    chunk_uuid = str(uuid.uuid4())
    
    # Metadata for PG
    metadata = {
        "file_name": doc_meta["file_name"],
        "page": page,
        "summary": summary,
        "category": doc_meta["category"],
        "chunk_id": chunk_uuid
    }

    # Using v2 method to match schema better
    pg.write_chunk_v2(
        chunk_uuid,
        doc_meta["doc_id"],
        chunk,
        embedding[0] if embedding else [],
        metadata
    )

    neo.write_chunk_graph(
        doc_meta["doc_id"],
        page,
        chunk_uuid,
        chunk,
        entity_json.get("entities", []),
        entity_json.get("relations", [])
    )

async def ingest_document(
    llm: InternalLLMProvider,
    parsed_pages: Dict[int, str],
    doc_meta: Dict
):
    pg = PostgresWriter()
    neo = Neo4jWriter()
    neo.ensure_neo4j_constraints()

    sem = asyncio.Semaphore(MAX_CONCURRENT_TASKS)
    tasks = []

    async def guarded(page, chunk):
        async with sem:
            await process_chunk(llm, pg, neo, doc_meta, page, chunk)

    for page, text in parsed_pages.items():
        chunks = splitter.split_text(text)
        for c in chunks:
            tasks.append(guarded(page, c))

    await asyncio.gather(*tasks)

# =========================================================
# 👁️ VISION-ONLY MODE (PDF / IMAGE)
# =========================================================

async def vision_only_ingest(llm, images: List, doc_meta: Dict):
    pg = PostgresWriter()
    neo = Neo4jWriter()

    for idx, img in enumerate(images):
        desc = await llm.infer(
            VISION_SUMMARY_PROMPT,
            vision=True,
            image=img
        )

        emb = await llm.embed([desc])
        chunk_uuid = str(uuid.uuid4())
        
        metadata = {
            "file_name": doc_meta["file_name"],
            "page": idx + 1,
            "type": "vision_description",
            "category": doc_meta["category"]
        }

        pg.write_chunk_v2(
            chunk_uuid,
            doc_meta["doc_id"],
            desc,
            emb[0] if emb else [],
            metadata
        )

        neo.write_chunk_graph(
            doc_meta["doc_id"],
            idx + 1,
            chunk_uuid,
            desc,
            [],
            []
        )

# =========================================================
# 🧩 GLOBAL SUMMARY & THEMES
# =========================================================

async def generate_document_summary(llm, full_text: str, doc_id: str):
    result = await llm.infer(
        GLOBAL_SUMMARY_PROMPT.format(content=full_text[:10000]) # truncating for safety
    )
    # extract json
    json_match = re.search(r'\{.*\}', result, re.DOTALL)
    if json_match:
        result = json_match.group(0)

    try:
        summary = json.loads(result)
    except Exception as e:
         log.error(f"Failed to parse Global Summary JSON: {e}")
         return

    driver = neo4j_client.driver

    with driver.session() as s:
        s.run("""
        MATCH (d:Document {id:$doc})
        MERGE (s:Summary {text:$text})
        MERGE (d)-[:HAS_SUMMARY]->(s)
        """, doc=doc_id, text=summary.get("global_summary", ""))

        for t in summary.get("themes", []):
            s.run("""
            MATCH (d:Document {id:$doc})
            MERGE (t:Theme {name:$name, description:$desc})
            MERGE (d)-[:HAS_THEME]->(t)
            """, doc=doc_id, name=t.get("name", ""), desc=t.get("description", ""))

# =========================================================
# ✅ ENTRYPOINT
# =========================================================

async def run_ingestion(parsed_doc: Dict):
    """
    Main entry point for ingestion.
    parsed_doc = {
        "file_name": "...",
        "category": "...",
        "pages": {1: "text", 2: "text"},
        "confidence": 0.85,
        "images": [...]
    }
    """
    llm = InternalLLMProvider()
    # Neo4jWriter.ensure_neo4j_constraints()

    doc_id = str(uuid.uuid4())
    doc_meta = {
        "doc_id": doc_id,
        "file_name": parsed_doc["file_name"],
        "category": parsed_doc["category"]
    }

    if (
        VISION_ENABLED
        and parsed_doc.get("confidence", 1.0) < FORCE_VISION_PDF_CONFIDENCE
        and parsed_doc.get("images")
    ):
        log.warning("⚠️ Vision-only mode triggered")
        await vision_only_ingest(llm, parsed_doc["images"], doc_meta)
        return

    await ingest_document(
        llm,
        parsed_doc["pages"],
        doc_meta
    )

    full_text = "\n".join(parsed_doc["pages"].values())
    await generate_document_summary(llm, full_text, doc_id)
    print(f"Ingestion complete for {doc_meta['file_name']}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Unified Enterprise Ingestion")
    parser.add_argument("--file", required=True, help="Path to document")
    parser.add_argument("--category", default="general", help="Document category")
    
    args = parser.parse_args()
    
    if not os.path.exists(args.file):
        print(f"Error: File not found: {args.file}")
        exit(1)

    print(f"Parsing {args.file}...")
    
    # Use unstructured to parse
    try:
        elements = partition(filename=args.file, include_page_breaks=True, strategy="hi_res")
    except Exception as e:
        print(f"Parsing failed: {e}. Falling back to fast strategy.")
        elements = partition(filename=args.file, include_page_breaks=True)

    pages = {}
    current_page = 1
    page_text = []
    
    for el in elements:
        if hasattr(el, "metadata") and el.metadata.page_number:
            p_num = el.metadata.page_number
            if p_num != current_page:
                if page_text:
                    pages[current_page] = "\n\n".join(page_text)
                current_page = p_num
                page_text = []
        
        if hasattr(el, "text"):
            page_text.append(el.text)
            
    # Flush last page
    if page_text:
        pages[current_page] = "\n\n".join(page_text)

    # OUTPUT TEXT FILE
    output_dir = "extracted_data"
    os.makedirs(output_dir, exist_ok=True)
    txt_output_path = os.path.join(output_dir, f"{os.path.basename(args.file)}.txt")
    
    with open(txt_output_path, "w", encoding="utf-8") as f:
        f.write(f"--- Extracted Data for {os.path.basename(args.file)} ---\n\n")
        for p_num in sorted(pages.keys()):
            f.write(f"[PAGE {p_num}]\n")
            f.write(pages[p_num])
            f.write("\n\n" + "-"*40 + "\n\n")
            
    print(f"✔ Extracted text saved to: {txt_output_path}")

    # Construct parsed_doc
    parsed_doc = {
        "file_name": os.path.basename(args.file),
        "category": args.category,
        "pages": pages,
        "confidence": 1.0, # Placeholder
        "images": [] 
    }
    
    print(f"Starting ingestion with {len(pages)} pages.")
    asyncio.run(run_ingestion(parsed_doc))
