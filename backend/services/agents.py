import hashlib
import uuid
import logging
from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client
from services.llm_service import get_embedding, extract_entities
from utils.extractors import (
    extract_pdf_content, 
    extract_docx_content, 
    extract_csv_excel_content, 
    extract_pptx_content,
    split_text
)

logger = logging.getLogger(__name__)

class ContentExtractorAgent:
    """Agent responsible for selecting the right extractor and retrieving text content."""
    
    def extract(self, file_bytes, filename: str) -> str:
        filename_lower = filename.lower()
        try:
            if filename_lower.endswith('.pdf'):
                return extract_pdf_content(file_bytes)
            elif filename_lower.endswith('.docx'):
                return extract_docx_content(file_bytes)
            elif filename_lower.endswith('.pptx') or filename_lower.endswith('.ppt'):
                return extract_pptx_content(file_bytes)
            elif filename_lower.endswith(('.csv', '.xlsx', '.xls')):
                return extract_csv_excel_content(file_bytes, filename)
            elif filename_lower.endswith('.txt'):
                return file_bytes.decode('utf-8')
            else:
                # Default fallback for text-based files
                return file_bytes.decode('utf-8')
        except Exception as e:
            logger.error(f"Error extracting content from {filename}: {e}")
            raise ValueError(f"Failed to process file {filename}: {str(e)}")

class KnowledgeGraphAgent:
    """Agent responsible for populating the Knowledge Graph."""
    
    def process_chunk(self, doc_id: str, chunk: str, bu_id: str, filename: str):
        entities = extract_entities(chunk)
        for entity in entities:
             neo4j_client.query("""
                MERGE (d:Document {id: $doc_id})
                SET d.title = $title, d.bu_id = $bu_id
                MERGE (c:Concept {name: $entity_name, bu_id: $bu_id})
                MERGE (c)-[:MENTIONED_IN]->(d)
            """, {"doc_id": doc_id, "title": filename, "bu_id": bu_id, "entity_name": entity})

class VectorStoreAgent:
    """Agent responsible for generating embeddings and storing them in Postgres."""
    
    def store(self, bu_id: str, doc_id: str, filename: str, chunk: str):
        vector = get_embedding(chunk)
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO document_chunks (bu_id, doc_id, title, content, embedding)
                VALUES (%s, %s, %s, %s, %s)
            """, (bu_id, doc_id, filename, chunk, vector))
            conn.commit()
        finally:
            conn.close()

class IngestionCoordinator:
    """Orchestrates the ingestion process."""
    
    def __init__(self):
        self.extractor = ContentExtractorAgent()
        self.kg_agent = KnowledgeGraphAgent()
        self.vector_agent = VectorStoreAgent()

    def get_file_hash(self, file_bytes) -> str:
        return hashlib.md5(file_bytes).hexdigest()

    def check_exists(self, bu_id: str, file_hash: str) -> bool:
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM documents WHERE bu_id = %s AND file_hash = %s", 
                    (bu_id, file_hash)
                )
                return cur.fetchone() is not None
        finally:
            conn.close()

    def register_document(self, bu_id: str, filename: str, file_hash: str) -> str:
        """Registers the document and returns a new doc_id."""
        doc_id = str(uuid.uuid4())
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO documents (id, bu_id, filename, file_hash, status)
                    VALUES (%s, %s, %s, %s, 'PROCESSING')
                """, (doc_id, bu_id, filename, file_hash))
                conn.commit()
        finally:
            conn.close()
        return doc_id

    def update_status(self, doc_id: str, status: str, error: str = None):
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE documents 
                    SET status = %s, error_message = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                """, (status, error, doc_id))
                conn.commit()
        finally:
            conn.close()

    async def process_generator(self, file_bytes, filename: str, bu_id: str):
        """Async generator that yields progress steps."""
        yield {"step": "init", "message": f"Starting ingestion for {filename}", "filename": filename}

        # 1. Incremental Check
        file_hash = self.get_file_hash(file_bytes)
        if self.check_exists(bu_id, file_hash):
            yield {"step": "skipped", "message": f"File {filename} already exists.", "filename": filename}
            return

        # 2. Register Document
        doc_id = self.register_document(bu_id, filename, file_hash)
        yield {"step": "registered", "message": "Document registered in database.", "filename": filename}

        try:
            # 3. Extract Content
            yield {"step": "extraction", "message": "Extracting content...", "filename": filename}
            content = self.extractor.extract(file_bytes, filename)
            
            # 4. Chunk
            yield {"step": "chunking", "message": "Splitting text into chunks...", "filename": filename}
            chunks = split_text(content)
            total_chunks = len(chunks)
            if total_chunks == 0:
                # Handle empty content
                yield {"step": "vectorization", "message": "No content to process.", "filename": filename}

            # 5. Process Chunks (KG + Vector)
            yield {"step": "processing", "message": f"Processing {total_chunks} chunks (Vector + KG)...", "filename": filename, "total_chunks": total_chunks}
            
            for i, chunk in enumerate(chunks):
                self.vector_agent.store(bu_id, doc_id, filename, chunk)
                self.kg_agent.process_chunk(doc_id, chunk, bu_id, filename)
                # Yield progress every 5 chunks or for the last one
                if (i + 1) % 5 == 0 or (i + 1) == total_chunks:
                     yield {"step": "progress", "processed": i + 1, "total": total_chunks, "filename": filename}

            # 6. Mark Complete
            self.update_status(doc_id, 'COMPLETED')
            yield {"step": "completed", "message": "Ingestion completed successfully.", "filename": filename, "doc_id": doc_id}

        except Exception as e:
            self.update_status(doc_id, 'FAILED', str(e))
            logger.error(f"Ingestion failed for {filename}: {e}")
            yield {"step": "failed", "message": f"Error: {str(e)}", "filename": filename}
            raise e
