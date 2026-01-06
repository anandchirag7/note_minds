from typing import List, Any
try:
    from langchain_core.retrievers import BaseRetriever
    from langchain_core.documents import Document
    from langchain_core.callbacks import CallbackManagerForRetrieverRun
except ImportError:
    from langchain.schema import BaseRetriever, Document
    from langchain.callbacks.manager import CallbackManagerForRetrieverRun
from pydantic import Field

# Import database connection from NoteMinds backend
from db.postgres import get_db_connection
from rag_implement.config import get_embeddings

class PostgresRetriever(BaseRetriever):
    """
    Retriever that queries the 'document_chunks' table in Postgres using pgvector.
    Inherits from LangChain's BaseRetriever.
    """
    
    tenant_id: str = Field(default="enterprise_default")
    k: int = Field(default=5)
    
    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> List[Document]:
        
        # 1. Generate embedding for the query
        embed_model = get_embeddings()
        query_embedding = embed_model.embed_query(query)
        
        # 2. Query Postgres
        conn = get_db_connection()
        results = []
        try:
            with conn.cursor() as cur:
                # Using cosine distance operator <=> 
                # Selecting id (chunk_uuid), content, metadata, and separate doc_id/bu_id fields if needed
                cur.execute("""
                    SELECT id, content, metadata, 1 - (embedding <=> %s::vector) as similarity
                    FROM document_chunks
                    WHERE bu_id = %s
                    ORDER BY embedding <=> %s
                    LIMIT %s
                """, (query_embedding, self.tenant_id, query_embedding, self.k))
                
                rows = cur.fetchall()
                
                # 3. Convert to LangChain Documents
                for row in rows:
                    # row: (id, content, metadata_json, similarity)
                    chunk_id = str(row[0])
                    content = row[1]
                    metadata = row[2] if row[2] else {}
                    similarity = row[3]
                    
                    # Ensure chunk_id is in metadata for downstream graph usage
                    metadata["chunk_id"] = chunk_id
                    metadata["score"] = float(similarity)
                    
                    doc = Document(page_content=content, metadata=metadata)
                    results.append(doc)
        finally:
            conn.close()
            
        return results
