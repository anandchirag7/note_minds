import os
import psycopg2
from psycopg2.extras import RealDictCursor
from pgvector.psycopg2 import register_vector
from dotenv import load_dotenv

load_dotenv()

def get_db_connection():
    conn = psycopg2.connect(
        host=os.getenv("PG_HOST"),
        port=os.getenv("PG_PORT"),
        database=os.getenv("PG_DB"),
        user=os.getenv("PG_USER"),
        password=os.getenv("PG_PASS")
    )
    # Register PGVector
    register_vector(conn)
    return conn

def init_db():
    conn = get_db_connection()
    cur = conn.cursor()
    
    # Enable pgvector extension
    cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
    
    # Create chunks table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS document_chunks (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            bu_id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            title TEXT,
            content TEXT,
            metadata JSONB,
            embedding vector(1024),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS documents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            bu_id TEXT NOT NULL,
            filename TEXT,
            file_hash TEXT,
            status TEXT,
            error_message TEXT,
            total_pages INTEGER,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(bu_id, file_hash)
        );
    """)

    # Migration for existing tables
    try:
        cur.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS total_pages INTEGER;")
        conn.commit()
    except Exception as e:
        print(f"Migration warning: {e}")
    
    # Create index for vector search
    # Note: Using HNSW index for better performance with large datasets
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_chunks_embedding 
        ON document_chunks USING hnsw (embedding vector_cosine_ops);
    """)
    
    conn.commit()
    cur.close()
    conn.close()
    print("Postgres initialized with PGVector.")

if __name__ == "__main__":
    init_db()
