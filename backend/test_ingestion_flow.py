import asyncio
import os
import uuid
from services.universal_ingestion import UniversalIngestor
from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client

# Explicitly load .env if running standalone
from dotenv import load_dotenv
load_dotenv()

async def run_test():
    filename = "7m.pdf"
    file_path = os.path.join(os.getcwd(), filename)
    
    if not os.path.exists(file_path):
        print(f"Error: {filename} not found in {os.getcwd()}")
        return

    print(f"Reading {filename}...")
    with open(file_path, "rb") as f:
        file_bytes = f.read()

    bu_id = "test_bu"
    
    # Clean up existing
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        print(f"Cleaning up previous runs for {filename}...")
        cur.execute("DELETE FROM documents WHERE bu_id = %s AND filename = %s", (bu_id, filename))
        conn.commit()
    finally:
        conn.close()

    doc_id = str(uuid.uuid4())
    
    print(f"Starting Ingestion. Doc ID: {doc_id}")
    ingestor = UniversalIngestor(bu_id, doc_id, filename)
    
    try:
        async for step in ingestor.ingest_file(file_bytes):
            print(f"[{step.get('step')}] {step.get('message')}")
            if step.get('step') == 'failed':
                print("Ingestion Failed.")
                return
    except Exception as e:
        print(f"Exception during ingestion: {e}")
        return

    print("\n--- Verification ---")

    # 1. Verify Postgres Documents Table
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, status, total_pages FROM documents WHERE id = %s", (doc_id,))
            doc = cur.fetchone()
            if doc:
                print(f"[Postgres] Document found: ID={doc[0]}, Status={doc[1]}, Pages={doc[2]}")
            else:
                print(f"[Postgres] ERROR: Document {doc_id} not found in 'documents' table.")

            # 2. Verify Postgres Chunks
            cur.execute("SELECT count(*) FROM document_chunks WHERE doc_id = %s", (doc_id,))
            chunks_count = cur.fetchone()[0]
            print(f"[Postgres] Document Chunks count: {chunks_count}")
    finally:
        conn.close()

    # 3. Verify Neo4j Graph
    try:
        results = neo4j_client.query("""
            MATCH (d:Document {id: $doc_id})
            OPTIONAL MATCH (d)-[:HAS_PAGE]->(p)
            OPTIONAL MATCH (p)-[:HAS_TEXT_BLOCK]->(tb)
            OPTIONAL MATCH (p)-[:HAS_FIGURE]->(f)
            OPTIONAL MATCH (p)-[:HAS_TABLE]->(t)
            RETURN d.id as doc_id, count(DISTINCT p) as page_count, count(tb) as text_blocks, count(f) as figures, count(t) as tables
        """, {"doc_id": doc_id})
        
        if results:
            r = results[0]
            print(f"[Neo4j] Graph Nodes Check:")
            print(f"  - Document ID: {r['doc_id']}")
            print(f"  - Pages: {r['page_count']}")
            print(f"  - Text Blocks: {r['text_blocks']}")
            print(f"  - Figures: {r['figures']}")
            print(f"  - Tables: {r['tables']}")
        else:
             print("[Neo4j] No results found for document.")
             
    except Exception as e:
        print(f"[Neo4j] Verification Failed (Connection error likely): {e}")

if __name__ == "__main__":
    asyncio.run(run_test())
