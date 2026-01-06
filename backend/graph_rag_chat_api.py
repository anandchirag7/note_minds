from fastapi import FastAPI
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
import psycopg2, requests, json
from neo4j import GraphDatabase

from services.llm_service import get_embedding, chat_completion
from db.postgres import get_db_connection
from db.neo4j_service import neo4j_client

# =========================================================
# CONFIG
# =========================================================

TENANT_ID = "enterprise_default"

# =========================================================
# CONNECTIONS
# =========================================================

# Connections are handled by services


# =========================================================
# FASTAPI APP
# =========================================================

app = FastAPI(title="Enterprise Graph-RAG++ API")

# =========================================================
# REQUEST / RESPONSE MODELS
# =========================================================

class Scope(BaseModel):
    document_ids: Optional[List[str]] = []
    department: Optional[str] = "general"
    tenant_id: Optional[str] = TENANT_ID
    version_from: Optional[str] = None
    version_to: Optional[str] = None

class ChatRequest(BaseModel):
    query: str
    mode: Optional[str] = "chat"  
    scope: Scope

# =========================================================
# AI HELPERS
# =========================================================

# Using services.llm_service directly


# =========================================================
# VECTOR SEARCH (pgvector)
# =========================================================

def vector_search(query: str, limit: int = 15):
    q_emb = get_embedding(query)
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT id, content, metadata
            FROM document_chunks
            WHERE bu_id = %s
            ORDER BY embedding <=> %s
            LIMIT %s
        """, (TENANT_ID, str(q_emb), limit))
        return cur.fetchall()
    finally:
        conn.close()

# =========================================================
# GRAPH EXPANSION (Neo4j)
# =========================================================

def graph_expand(node_ids: List[str]):
    # Note: node_ids from vector search might be UUIDs in 'document_chunks'. 
    # Logic: Need to map chunk IDs to graph nodes if they differ, or assume they are mapped.
    # For now, we assume implicit mapping or simple expansion for context.
    # The original query looked for (s {id:$id}), implying the vector search returned sentence IDs.
    
    results = []
    # Adjust query to match schema if necessary. 
    # Current schema in enterprise_ingestion uses 'Sentence' with 'id'.
    query = """
        MATCH (s {id:$id})
        OPTIONAL MATCH (s)<-[:HAS_SENTENCE]-(p)
        OPTIONAL MATCH (p)<-[:HAS_PARAGRAPH]-(sec)
        OPTIONAL MATCH (sec)<-[:HAS_SECTION]-(d:Document)
        RETURN
          d.name AS document,
          sec.title AS section,
          p.text AS paragraph,
          s.text AS sentence,
          s.id AS sentence_id
    """
    for nid in node_ids:
        recs = neo4j_client.query(query, {"id": nid})
        results.extend(recs)
    return results

# =========================================================
# SPECIALIZED REASONING MODES
# =========================================================

def causal_reasoning(a: str, b: str):
    query = """
        MATCH path =
          (a:Concept {name:$a})
          -[:DEPENDS_ON|CAUSES|LEADS_TO*1..6]->
          (b:Concept {name:$b})
        WITH nodes(path) AS ns
        MATCH (p:Paragraph)-[:MENTIONS]->(c)
        WHERE c IN ns
        RETURN p.text AS paragraph, c.name AS concept
    """
    return neo4j_client.query(query, {"a": a, "b": b})

def version_diff(doc: str, v1: str, v2: str):
    query = """
        MATCH (d2:Document {name:$doc, version:$v2})
        -[:PREVIOUS_VERSION]->(d1:Document {version:$v1})
        MATCH (p2:Paragraph)-[:BELONGS_TO]->(d2)
        OPTIONAL MATCH (p2)-[:MODIFIED_FROM]->(p1)
        RETURN p1.text AS before, p2.text AS after
    """
    return neo4j_client.query(query, {"doc": doc, "v1": v1, "v2": v2})

# =========================================================
# CONTEXT BUILDER
# =========================================================

def build_context(graph_rows):
    ctx = []
    for r in graph_rows:
        ctx.append({
            "sentence_id": r.get("sentence_id"),
            "document": r.get("document"),
            "section": r.get("section"),
            "text": r.get("sentence") or r.get("paragraph")
        })
    return ctx

# =========================================================
# MAIN CHAT ENDPOINT
# =========================================================

@app.post("/chat/query")
def chat(req: ChatRequest):

    # -------------------------------
    # MODE: CAUSAL (A -> B)
    # -------------------------------
    if "leads to" in req.query.lower():
        a, b = req.query.split("leads to")
        evidence = causal_reasoning(a.strip(), b.strip())
        answer = chat_completion([
            {"role": "user", "content": f"Explain the causal relationship between {a} and {b} step by step using this evidence: {evidence}"}
        ])
        return {"answer": answer, "evidence": evidence}

    # -------------------------------
    # MODE: VERSION DIFF
    # -------------------------------
    if req.scope.version_from and req.scope.version_to:
        diffs = version_diff(
            req.scope.document_ids[0],
            req.scope.version_from,
            req.scope.version_to
        )
        summary = chat_completion([
            {"role": "user", "content": f"Summarize key changes between versions based on these diffs: {diffs}"}
        ])
        return {"summary": summary, "changes": diffs}

    # -------------------------------
    # STANDARD GRAPH-RAG++
    # -------------------------------
    candidates = vector_search(req.query)
    node_ids = [c[0] for c in candidates]
    graph_ctx = graph_expand(node_ids)
    context = build_context(graph_ctx)

    # -------------------------------
    # LAYMAN MODE
    # -------------------------------
    system_prompt = (
        "Explain in simple, non-technical terms."
        if "simple" in req.query.lower()
        else
        "Answer precisely with citations."
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"Question: {req.query}\nContext: {context}\nRules: 1. Only use provided context. 2. Cite sentence_id. 3. If not found, say 'Not available'."}
    ]
    answer = chat_completion(messages)

    return {
        "answer": answer,
        "citations": context
    }
