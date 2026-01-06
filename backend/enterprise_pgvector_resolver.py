import sys
import os
import json
import argparse
from typing import List, Dict

# Adjust path to allow imports from backend root
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from rag_implement.config import get_embeddings, get_llm
from db.postgres import get_db_connection
from psycopg2.extras import RealDictCursor

def search_pgvector(question: str, limit: int = 5) -> List[Dict]:
    """
    Embeds the question and searches the document_chunks table.
    """
    print(f"DEBUG: Embedding question: '{question}'...")
    emb_model = get_embeddings()
    query_embedding = emb_model.embed_query(question)
    
    conn = get_db_connection()
    try:
        # PGVector Cosine Similarity is defined by <=> operator (distance). 
        # 1 - distance is similarity, but for sorting we just want smallest distance.
        sql = """
            SELECT 
                id, 
                doc_id, 
                title, 
                content, 
                metadata, 
                1 - (embedding <=> %s::vector) as similarity,
                (embedding <=> %s::vector) as distance
            FROM document_chunks
            ORDER BY embedding <=> %s::vector ASC
            LIMIT %s
        """
        
        # Use RealDictCursor to get dictionary results
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # Pass embedding as list (3 times now)
        cur.execute(sql, (query_embedding, query_embedding, query_embedding, limit))
        results = cur.fetchall()
        cur.close()
        
        return results

    finally:
        conn.close()

def generate_answer(question: str, chunks: List[Dict]) -> str:
    """
    Generates an answer using the LLM based on retrieved chunks.
    """
    if not chunks:
        return "No relevant information found."
        
    context_text = ""
    for i, c in enumerate(chunks):
        meta = c.get('metadata') or {}
        # Try to resolve a friendly source name
        source = c.get('title') 
        if not source and isinstance(meta, dict):
            source = meta.get('filename') or meta.get('source')
        if not source:
            source = c.get('doc_id')
            
        context_text += f"--- Source {i+1} ({source}) ---\n{c['content']}\n\n"
    
    print(f"DEBUG: Context length: {len(context_text)} chars")
        
    llm = get_llm()
    
    # We can import these from langchain_core or rely on the adapter to handle dicts if we prefer
    # But get_llm returns a LangChain compatible model, so let's use messages.
    from langchain_core.messages import HumanMessage, SystemMessage
    
    system_prompt = (
        "You are a helpful assistant. Answer the user's question based ONLY on the provided Context.\n"
        "If the answer is not in the context, say so.\n"
        "Cite the sources using the Format 'Source X' where appropriate."
    )
    
    user_prompt = f"Context:\n{context_text}\n\nQuestion: {question}"
    
    response = llm.invoke([
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_prompt)
    ])
    
    return response.content

def main():
    parser = argparse.ArgumentParser(description="PGVector RAG Resolver")
    parser.add_argument("question", help="The natural language question")
    parser.add_argument("--limit", type=int, default=5, help="Number of chunks to retrieve")
    args = parser.parse_args()
    
    print("=" * 60)
    print(f"QUESTION: {args.question}")
    print("=" * 60)
    
    try:
        chunks = search_pgvector(args.question, limit=args.limit)
        print(f"DEBUG: Retrieved {len(chunks)} chunks.")
        
        for i, c in enumerate(chunks):
             # Extract filename from metadata if possible for debug view
             meta = c.get('metadata') or {}
             fname = meta.get('filename') if isinstance(meta, dict) else 'N/A'
             print(f"[Chunk {i+1}] Sim: {c['similarity']:.4f} | Dist: {c['distance']:.4f} | ID: {c['id']} | File: {fname}")
        
        print("-" * 60)
        print("Generating Answer...")
        
        answer = generate_answer(args.question, chunks)
        
        print("\nANSWER:")
        print(answer)
        print("=" * 60)
        
    except Exception as e:
        print(f"\nError: {e}")
        # Optional: print full traceback if debug needed
        # import traceback
        # traceback.print_exc()

if __name__ == "__main__":
    main()
