import os
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Body
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from db.postgres import init_db
from db.neo4j_service import neo4j_client
import json
from fastapi.responses import StreamingResponse

from services.llm_service import chat_completion, get_embedding
from db.postgres import get_db_connection

app = FastAPI(title="NoteMinds Scalable RAG Backend")

# Setup CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
async def startup_event():
    init_db()
    neo4j_client.init_schema()

from services.universal_ingestion import UniversalIngestor
import uuid

@app.post("/ingest")
async def ingest_files(files: List[UploadFile] = File(...), bu_id: str = Form(...)):
    async def process_stream():
        for file in files:
            file_bytes = await file.read()
            doc_id = str(uuid.uuid4())
            ingestor = UniversalIngestor(bu_id, doc_id, file.filename)
            
            async for progress in ingestor.ingest_file(file_bytes):
                yield json.dumps(progress) + "\n"

    return StreamingResponse(process_stream(), media_type="application/x-ndjson")

@app.post("/chat")
async def chat(
    message: str = Form(...), 
    bu_id: str = Form(...), 
    history: Optional[str] = Form(None),
    doc_ids: Optional[str] = Form(None)
):
    # 1. Get embedding for the query
    query_vector = get_embedding(message)
    
    # 2. Search Postgres for relevant chunks
    conn = get_db_connection()
    cur = conn.cursor()
    
    sql_query = """
        SELECT content, title 
        FROM document_chunks 
        WHERE bu_id = %s 
    """
    params = [bu_id]

    if doc_ids:
        try:
            target_ids = json.loads(doc_ids)
            if target_ids:
                sql_query += " AND doc_id = ANY(%s) "
                params.append(target_ids)
        except:
            print("Failed to parse doc_ids")

    sql_query += " ORDER BY embedding <=> %s::vector LIMIT 5 "
    params.append(query_vector)

    cur.execute(sql_query, tuple(params))
    results = cur.fetchall()
    conn.close()
    
    # 3. Build Context
    context = "\n\n".join([f"Source: {r[1]}\nContent: {r[0]}" for r in results])
    
    # 4. Generate Answer
    system_prompt = f"""You are a research assistant. Use the following context to answer.
    
    If the user asks for a visualization, chart, or graph, generate a JSON object wrapped in a code block with the language identifier "chart".
    The JSON schema is:
    {{
      "type": "bar" | "line" | "area" | "pie",
      "title": "Chart Title",
      "xAxisLabel": "Label for X Axis",
      "yAxisLabel": "Label for Y Axis",
      "data": [
        {{ "name": "Category 1", "value": 100 }},
        {{ "name": "Category 2", "value": 200 }}
      ]
    }}
    Ensure the data keys are exactly "name" and "value".

    Context:
    {context}"""
    
    # Ensure history is a list
    chat_history = []
    if history:
        try:
            import json
            chat_history = json.loads(history)
        except:
            print("Failed to parse history JSON, using empty list")
            
    messages = [{"role": "system", "content": system_prompt}] + chat_history + [{"role": "user", "content": message}]
    
    response_data = chat_completion(messages, return_full_response=True)
    
    # Handle legacy string return in case logic changes
    if isinstance(response_data, str):
        answer = response_data
        reasoning = None
    else:
        answer = response_data["content"]
        reasoning = response_data["reasoning"]

    return {
        "answer": answer, 
        "reasoning": reasoning,
        "sources": [r[1] for r in results]
    }

@app.get("/documents")
async def get_documents(bu_id: str):
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, filename, status, created_at FROM documents WHERE bu_id = %s ORDER BY created_at DESC", (bu_id,))
        results = cur.fetchall()
        # Map to frontend expected format
        documents = [
            {
                "id": str(r[0]), 
                "title": r[1], # Frontend likely expects 'title' or 'name'
                "filename": r[1],
                "status": r[2],
                "created_at": r[3].isoformat() if r[3] else None
            } 
            for r in results
        ]
        return documents
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

@app.get("/mindmap")
async def get_mindmap(bu_id: str, doc_id: Optional[str] = None):
    try:
        # Fetch Entities for this BU or specific Document
        if doc_id:
            query = """
            MATCH (d:Document {id: $doc_id})-[:MENTIONED_IN]-(c:Concept)
            RETURN c.name as label, 1 as weight
            LIMIT 30
            """
            params = {"doc_id": doc_id}
            title = f"Document: {doc_id[:8]}"
        else:
            query = """
            MATCH (c:Concept {bu_id: $bu_id})
            RETURN c.name as label, count{ (c)-[:MENTIONED_IN]->() } as weight
            ORDER BY weight DESC
            LIMIT 30
            """
            params = {"bu_id": bu_id}
            title = bu_id.replace("_", " ").title()

        results = neo4j_client.query(query, params)
        
        # Format for React Flow / Mind Map
        return {
            "label": title,
            "description": f"Knowledge graph for {title}",
            "children": [{"label": r['label'], "description": f"Relevance: {r['weight']}"} for r in results]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
