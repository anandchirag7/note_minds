import os
import argparse
import uuid
import json
import hashlib
import mimetypes
import requests
import pandas as pd
import psycopg2
from neo4j import GraphDatabase
from unstructured.partition.auto import partition
from unstructured.documents.elements import (
    Title, NarrativeText, Table, Image, ListItem, Header, Footer
)
import spacy
import pytesseract

# Configure Tesseract path for Windows if not in PATH
if os.name == 'nt':
    tesseract_path = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    if os.path.exists(tesseract_path):
        pytesseract.pytesseract.tesseract_cmd = tesseract_path

nlp = spacy.load("en_core_web_sm")
from services.llm_service import get_embedding, summarize_text, extract_entities
from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client

TENANT_ID = "enterprise_default"

def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def split_sentences(text):
    doc = nlp(text)
    return [s.text.strip() for s in doc.sents if len(s.text.strip()) > 5]

def enrich_text(text):
    summary = summarize_text(text)
    concepts = extract_entities(text)
    return {
        "summary": summary,
        "concepts": concepts
    }

def store_embedding(node_id, text, embedding, metadata):
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO document_chunks (
                id,
                bu_id,
                doc_id, 
                content,
                embedding,
                metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
        """, (
            node_id,  # Using node_id as UUID for primary key 'id'
            TENANT_ID, # mapping tenant_id to bu_id
            metadata.get("doc_id", "unknown"),
            text,
            embedding,
            json.dumps(metadata)
        ))
        conn.commit()
    finally:
        conn.close()

def create_node(tx, label, props):
    q = f"""
    MERGE (n:{label} {{id: $id}})
    SET n += $props
    """
    tx.run(q, id=props["id"], props=props)

def relate(tx, src, rel, tgt):
    tx.run(f"""
    MATCH (a {{id: $src}}), (b {{id: $tgt}})
    MERGE (a)-[:{rel}]->(b)
    """, src=src, tgt=tgt)

def ingest_file(file_path):
    doc_uuid = str(uuid.uuid4())
    file_type = mimetypes.guess_type(file_path)[0]

    # Extensive extraction configuration
    elements = partition(
        filename=file_path,
        strategy="hi_res",
        infer_table_structure=True,
        include_page_breaks=True
    )

    # Prepare text output
    output_dir = "extracted_data"
    os.makedirs(output_dir, exist_ok=True)
    base_name = os.path.basename(file_path)
    txt_output_path = os.path.join(output_dir, f"{base_name}.txt")
    
    with open(txt_output_path, "w", encoding="utf-8") as f:
        f.write(f"--- Extracted Data for {base_name} ---\n\n")

        with neo4j_client.driver.session() as session:

            # ---- Document Node ----
            session.execute_write(create_node, "Document", {
                "id": doc_uuid,
                "tenant_id": TENANT_ID,
                "name": os.path.basename(file_path),
                "file_type": file_type,
                "path": file_path
            })

            current_section = None

            for el in elements:
                node_id = str(uuid.uuid4())

                # =======================
                # SECTION
                # =======================
                if isinstance(el, Title):
                    session.execute_write(create_node, "Section", {
                        "id": node_id,
                        "tenant_id": TENANT_ID,
                        "title": el.text
                    })
                    session.execute_write(relate, doc_uuid, "HAS_SECTION", node_id)
                    current_section = node_id
                    
                    f.write(f"\n[SECTION] {el.text}\n")
                    f.write("-" * 40 + "\n")

                # =======================
                # PARAGRAPH
                # =======================
                elif isinstance(el, NarrativeText):
                    para_hash = hash_text(el.text)

                    session.execute_write(create_node, "Paragraph", {
                        "id": node_id,
                        "tenant_id": TENANT_ID,
                        "text": el.text,
                        "content_hash": para_hash
                    })
                    
                    f.write(f"[PARAGRAPH] {el.text}\n\n")

                    session.execute_write(
                        relate,
                        current_section or doc_uuid,
                        "HAS_PARAGRAPH",
                        node_id
                    )

                    sentences = split_sentences(el.text)

                    for s in sentences:
                        sent_id = str(uuid.uuid4())
                        sent_hash = hash_text(s)

                        session.execute_write(create_node, "Sentence", {
                            "id": sent_id,
                            "tenant_id": TENANT_ID,
                            "text": s,
                            "content_hash": sent_hash
                        })

                        session.execute_write(relate, node_id, "HAS_SENTENCE", sent_id)

                        # --- LLM enrichment ---
                        enrichment = enrich_text(s)
                        embedding = get_embedding(s)

                        store_embedding(
                            sent_id,
                            s,
                            embedding,
                            {
                                "summary": enrichment.get("summary"),
                                "concepts": enrichment.get("concepts"),
                                "doc_id": doc_uuid
                            }
                        )

                # =======================
                # TABLE
                # =======================
                elif isinstance(el, Table):
                    table_id = node_id
                    html = el.metadata.text_as_html

                    session.execute_write(create_node, "Table", {
                        "id": table_id,
                        "tenant_id": TENANT_ID,
                        "html": html
                    })
                    session.execute_write(relate, doc_uuid, "HAS_TABLE", table_id)
                    
                    f.write(f"[TABLE]\n{el.text}\n\n")

                    try:
                        df = pd.read_html(html)[0]
                    except Exception:
                        continue

                    for r, row in df.iterrows():
                        for c, val in row.items():
                            cell_id = str(uuid.uuid4())
                            val_str = str(val)

                            session.execute_write(create_node, "TableCell", {
                                "id": cell_id,
                                "tenant_id": TENANT_ID,
                                "row": int(r),
                                "column": str(c),
                                "value": val_str
                            })
                            session.execute_write(relate, table_id, "HAS_CELL", cell_id)

                            embedding = get_embedding(val_str)
                            store_embedding(
                                cell_id,
                                val_str,
                                embedding,
                                {"doc_id": doc_uuid, "type": "table_cell"}
                            )

                # =======================
                # IMAGE
                # =======================
                elif isinstance(el, Image):
                    img_id = node_id
                    session.execute_write(create_node, "Image", {
                        "id": img_id,
                        "tenant_id": TENANT_ID,
                        "image_path": el.metadata.image_path
                    })
                    session.execute_write(relate, doc_uuid, "HAS_IMAGE", img_id)

                # =======================
                # GENERIC / LIST ITEM / OTHER
                # =======================
                elif hasattr(el, "text") and el.text.strip():
                    # Fallback for ListItem, Header, Footer, etc.
                    para_hash = hash_text(el.text)
                    node_type = type(el).__name__

                    session.execute_write(create_node, "Paragraph", {
                        "id": node_id,
                        "tenant_id": TENANT_ID,
                        "text": el.text,
                        "content_hash": para_hash,
                        "type": node_type
                    })
                    
                    f.write(f"[{node_type.upper()}] {el.text}\n\n")

                    session.execute_write(
                        relate,
                        current_section or doc_uuid,
                        "HAS_PARAGRAPH",
                        node_id
                    )
                    
                    # Consider enriching if length is sufficient
                    if len(el.text) > 50:
                        sentences = split_sentences(el.text)
                        for s in sentences:
                            sent_id = str(uuid.uuid4())
                            session.execute_write(create_node, "Sentence", {
                                "id": sent_id,
                                "tenant_id": TENANT_ID,
                                "text": s,
                                "content_hash": hash_text(s)
                            })
                            session.execute_write(relate, node_id, "HAS_SENTENCE", sent_id)
                            
                            # Embed/Store
                            embedding = get_embedding(s)
                            store_embedding(sent_id, s, embedding, {"doc_id": doc_uuid, "type": node_type})

    print(f"✔ Ingested: {file_path}")
    print(f"✔ Extracted text saved to: {txt_output_path}")

def ingest_path(path):
    if os.path.isfile(path):
        ingest_file(path)
    else:
        for root, _, files in os.walk(path):
            for f in files:
                ingest_file(os.path.join(root, f))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ingest documents into the Enterprise GraphRAG pipeline.")
    parser.add_argument("--path", type=str, default="data/", help="Path to a file or directory to ingest.")
    parser.add_argument("--tenant_id", type=str, default="enterprise_default", help="Tenant ID (BU ID) for the ingestion.")
    
    args = parser.parse_args()
    
    # Update global TENANT_ID if provided
    if args.tenant_id:
        TENANT_ID = args.tenant_id
        
    print(f"Starting ingestion for Tenant: {TENANT_ID}")
    print(f"Source Path: {args.path}")
    
    ingest_path(args.path)
