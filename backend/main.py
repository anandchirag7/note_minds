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
    doc_ids: Optional[str] = Form(None),
    style: Optional[str] = Form("medium")
):
    try:
        from hybrid_resolver import run_hybrid_search
        
        # Parse history
        chat_history = []
        if history:
            try:
                chat_history = json.loads(history)
            except Exception:
                pass
        
        # Run Hybrid Search
        response = run_hybrid_search(message, history=chat_history, style=style)
        
        if isinstance(response, dict):
            answer = response.get("answer", "")
            sources = response.get("sources", [])
            reasoning = response.get("reasoning", "")
        else:
            answer = str(response)
            sources = []
            reasoning = None

        return {
            "answer": answer, 
            "reasoning": reasoning,
            "sources": sources
        }
    except Exception as e:
        print(f"Hybrid Search Error: {e}")
        return {
            "answer": f"Error occurred: {str(e)}",
            "reasoning": None,
            "sources": []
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
        # 1. OPTIMIZATION: Check for pre-generated MindMap JSON first
        if doc_id:
            # Get filename from Neo4j to find the JSON file
            # We need the filename that was used during ingestion
            res = neo4j_client.query("MATCH (d:Document {id: $doc_id}) RETURN d.filename as filename LIMIT 1", {"doc_id": doc_id})
            
            if res and res[0].get('filename'):
                filename = res[0]['filename']
                json_path = os.path.join(os.path.dirname(__file__), "mindmap_json", f"{filename}_mindmap.json")
                
                if os.path.exists(json_path):
                    try:
                        with open(json_path, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        
                        # Transform to React Flow / Tree format
                        return _transform_mindmap_json(data, filename)
                    except Exception as e:
                        print(f"Error reading MindMap JSON: {e}")
                        # Fallback to Neo4j logic below
            
        # 2. FALLBACK: Dynamic Neo4j Query (Existing Logic)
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

def _transform_mindmap_json(raw_data: dict, title: str) -> dict:
    """Transforms the ingested JSON structure into the UI-friendly MindMapData format."""
    
    def process_node(node):
        children = []
        
        # Process subsections
        if "subsections" in node:
            for sub in node["subsections"]:
                children.append(process_node(sub))
                
        # Process concepts
        if "concepts" in node:
            for concept in node["concepts"]:
                children.append({
                    "label": concept.get("name", "Unknown Concept"),
                    "description": concept.get("description", ""),
                    "children": [] # Concepts are usually leaves
                })
        
        return {
            "label": node.get("title", "Untitled Section"),
            "children": children
        }

    # Root
    root_children = []
    if "sections" in raw_data:
        for section in raw_data["sections"]:
            root_children.append(process_node(section))
            
    return {
        "label": title,
        "description": "Hierarchical Knowledge Map",
        "children": root_children
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
