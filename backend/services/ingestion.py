import uuid
from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client
from services.llm_service import get_embedding, extract_entities
from utils.extractors import extract_pdf_content, extract_docx_content, extract_csv_excel_content, split_text

from services.universal_ingestion import UniversalIngestor

async def process_and_ingest(file_bytes, filename, bu_id):
    # This function is now an async generator wrapper/adapter if needed, 
    # but the main logic is in UniversalIngestor.
    # However, the calling code in main.py expects a streaming response.
    # So we will define the generator usage there.
    # This function might be deprecated or used for non-streaming calls.
    
    # For backward compatibility or direct calls:
    doc_id = str(uuid.uuid4())
    ingestor = UniversalIngestor(bu_id, doc_id, filename)
    
    # We consume the generator completely
    async for step in ingestor.ingest_file(file_bytes):
        pass # Just run it
        
    return doc_id

def run_community_detection(bu_id):
    # This would call the Cypher queries discussed earlier 
    # to run GDS Leiden and create Community nodes.
    # Placeholder for brevity as it requires GDS plugin installed.
    print(f"Running community detection for {bu_id}...")
    pass
