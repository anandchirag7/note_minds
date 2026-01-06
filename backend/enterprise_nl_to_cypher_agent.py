import re
import sys
import json
import hashlib
from pathlib import Path
from typing import TypedDict, List, Dict
from langgraph.graph import StateGraph, END

from services import llm_service
from db.neo4j_service import neo4j_client

SCHEMA_FILE = "neo4j_schema_full.json"
SCHEMA_HASH_FILE = "neo4j_schema.hash"

# ============================================================
# STATE
# ============================================================

class ResolverState(TypedDict):
    question: str
    question_lc: str
    extracted_terms: List[str]
    schema: Dict
    cypher: str
    raw_result: list
    similarity_score: float
    confidence: float
    explanation: str
    reasoning: str
    paths: list

# ============================================================
# SCHEMA EXTRACTION + DIFF
# ============================================================

def extract_schema() -> Dict:
    schema = {"nodes": {}, "relationships": []}

    node_q = """
    CALL db.schema.nodeTypeProperties()
    YIELD nodeType, propertyName
    """
    for r in neo4j_client.query(node_q):
        label = r["nodeType"].replace(":", "")
        schema["nodes"].setdefault(label, set()).add(r["propertyName"])

    rel_q = """
    CALL db.schema.relationshipTypeProperties()
    YIELD relationshipType, sourceNodeType, targetNodeType, propertyName
    """
    for r in neo4j_client.query(rel_q):
        schema["relationships"].append({
            "type": r["relationshipType"],
            "from": r["sourceNodeType"].replace(":", ""),
            "to": r["targetNodeType"].replace(":", ""),
            "property": r["propertyName"]
        })

    schema["nodes"] = {k: list(v) for k, v in schema["nodes"].items()}
    return schema


def schema_hash(schema: Dict) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()


def load_schema(state: ResolverState):
    schema = extract_schema()
    h = schema_hash(schema)

    if not Path(SCHEMA_HASH_FILE).exists() or Path(SCHEMA_HASH_FILE).read_text() != h:
        Path(SCHEMA_FILE).write_text(json.dumps(schema, indent=2))
        Path(SCHEMA_HASH_FILE).write_text(h)

    state["schema"] = schema
    return state

# ============================================================
# NORMALIZE + EXTRACT TERMS
# ============================================================

def normalize_question(state: ResolverState):
    state["question_lc"] = state["question"].lower()
    return state


def extract_terms(state: ResolverState):
    prompt = f"""
    Extract key technical entities or concepts.
    Return ONLY JSON array.

    Question: "{state['question']}"
    """
    r = llm_service.chat_completion([{"role": "user", "content": prompt}])
    try:
        state["extracted_terms"] = json.loads(r[r.find("["):r.rfind("]")+1])
    except Exception:
        state["extracted_terms"] = re.findall(r"[a-z0-9\\-]{2,}", state["question_lc"])
    return state

# ============================================================
# CYPHER GENERATION (SCHEMA AWARE)
# ============================================================

def generate_cypher(state: ResolverState):
    prompt = f"""
    Use ONLY this schema:
    {json.dumps(state["schema"], indent=2)}

    Query terms:
    {state["extracted_terms"]}

    Requirements:
    - Cross-document matching allowed
    - Aggregate for coverage
    - Use Entity-based traversal
    - Read-only Cypher
    - LIMIT 50

    Return ONLY Cypher.
    """
    state["cypher"] = llm_service.chat_completion(
        [{"role": "user", "content": prompt}]
    ).strip()
    return state

# ============================================================
# CYPHER VALIDATION (SCHEMA GRAPH)
# ============================================================

def validate_cypher(state: ResolverState):
    cypher = state["cypher"]
    schema = state["schema"]

    labels = set(schema["nodes"].keys())
    rels = {r["type"] for r in schema["relationships"]}

    used_labels = set(re.findall(r":([A-Za-z0-9_]+)", cypher))
    used_rels = set(re.findall(r"\\[:([A-Za-z0-9_]+)\\]", cypher))

    if not used_labels.issubset(labels):
        raise ValueError(f"Invalid labels used: {used_labels - labels}")

    if not used_rels.issubset(rels):
        raise ValueError(f"Invalid relationships used: {used_rels - rels}")

    return state

# ============================================================
# EXECUTION
# ============================================================

def execute(state: ResolverState):
    state["raw_result"] = neo4j_client.query(state["cypher"])
    return state

# ============================================================
# GDS SIMILARITY SCORING
# ============================================================

def compute_similarity(state: ResolverState):
    try:
        q = """
        CALL gds.nodeSimilarity.stream({
          nodeProjection: ['Document','Chunk'],
          relationshipProjection: '*'
        })
        YIELD similarity
        RETURN avg(similarity) AS score
        """
        r = neo4j_client.query(q)
        state["similarity_score"] = round(r[0]["score"], 2) if r else 0.0
    except Exception:
        state["similarity_score"] = 0.0
    return state

# ============================================================
# PATH EXPLANATION (A → B)
# ============================================================

def explain_paths(state: ResolverState):
    terms = state["extracted_terms"][:2]
    if len(terms) < 2:
        state["paths"] = []
        return state

    q = """
    MATCH p =
      (e1:Entity)-[:MENTIONS]-(c1:Chunk)-[:CONTAINS*]->(d:Document)
      <-[:CONTAINS*]-(c2:Chunk)-[:MENTIONS]-(e2:Entity)
    WHERE e1.name_lc CONTAINS $a AND e2.name_lc CONTAINS $b
    RETURN p LIMIT 5
    """
    state["paths"] = neo4j_client.query(q, {"a": terms[0], "b": terms[1]})
    return state

# ============================================================
# CONFIDENCE
# ============================================================

def compute_confidence(state: ResolverState):
    coverage = len(state["raw_result"])
    sim = state["similarity_score"]
    state["confidence"] = round(min(0.6 * coverage + 0.4 * sim, 1.0), 2)
    return state

# ============================================================
# ANSWER
# ============================================================

def generate_answer(state: ResolverState):
    prompt = f"""
    Question: {state['question']}

    Evidence:
    {json.dumps(state['raw_result'], default=str)[:1500]}

    Paths:
    {json.dumps(state['paths'], default=str)[:1500]}

    Confidence: {state['confidence']}
    """
    state["explanation"] = llm_service.chat_completion(
        [{"role": "user", "content": prompt}]
    )
    return state

# ============================================================
# LANGGRAPH
# ============================================================

g = StateGraph(ResolverState)

g.add_node("normalize", normalize_question)
g.add_node("extract", extract_terms)
g.add_node("schema", load_schema)
g.add_node("cypher", generate_cypher)
g.add_node("validate", validate_cypher)
g.add_node("execute", execute)
g.add_node("gds", compute_similarity)
g.add_node("paths", explain_paths)
g.add_node("confidence", compute_confidence)
g.add_node("answer", generate_answer)

g.set_entry_point("normalize")
g.add_edge("normalize", "extract")
g.add_edge("extract", "schema")
g.add_edge("schema", "cypher")
g.add_edge("cypher", "validate")
g.add_edge("validate", "execute")
g.add_edge("execute", "gds")
g.add_edge("gds", "paths")
g.add_edge("paths", "confidence")
g.add_edge("confidence", "answer")
g.add_edge("answer", END)

resolver = g.compile()

# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python enterprise_graph_rag_ultimate.py \"question\"")
        sys.exit(1)

    result = resolver.invoke({"question": sys.argv[1]})

    print("\nQUESTION:", sys.argv[1])
    print("\nANSWER:", result["explanation"])
    print("\nCONFIDENCE:", result["confidence"])
