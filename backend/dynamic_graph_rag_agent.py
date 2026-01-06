import json, re, math
from typing import Dict, List
from collections import defaultdict
from langchain_neo4j import Neo4jGraph
try:
    from Levenshtein import ratio
except ImportError:
    # simple fallback if missing
    def ratio(s1, s2): return 1.0 if s1 == s2 else 0.0

from langgraph.graph import StateGraph, END
from langchain_core.messages import SystemMessage, HumanMessage

# Import Noteminds Config
from rag_implement.config import get_neo4j_creds, get_llm

# =========================================================
# CONFIG
# =========================================================
creds = get_neo4j_creds()
NEO4J_URI = creds["url"]
NEO4J_USER = creds["username"]
NEO4J_PASSWORD = creds["password"]

FUZZY_THRESHOLD = 0.75
CONFIDENCE_THRESHOLD = 0.4
MAX_HOPS = 4

# =========================================================
# NEO4J DRIVER
# =========================================================
# Global driver instance for Sandbox
from neo4j import GraphDatabase
driver = GraphDatabase.driver(
    NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)
)


# =========================================================
# INFERENCE API (LOCAL LLM)
# =========================================================
def call_inference_api(system_prompt: str, user_prompt: str) -> str:
    """
    Uses the internal NoteMinds Local LLM to generate Cypher.
    """
    llm = get_llm()
    
    # Combined prompt or message list
    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_prompt)
    ]
    
    try:
        response = llm.invoke(messages)
        content = response.content
        
        # Clean up code blocks
        if "```cypher" in content:
            content = content.split("```cypher")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()
        else:
            content = content.strip()
            
        return content
    except Exception as e:
        print(f"LLM Call Error: {e}")
        return ""

# =========================================================
# TEXT + FUZZY UTILS
# =========================================================
def normalize(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())

def fuzzy_match(term, candidates):
    best, score = None, 0
    if not candidates:
        return None, 0
    for c in candidates:
        s = ratio(normalize(term), normalize(c))
        if s > score:
            best, score = c, s
    return best, score

# =========================================================
# SCHEMA EXTRACTION (RUNTIME)
# =========================================================
def extract_schema() -> Dict:
    print("DEBUG: Extracting schema...") 
    schema = {
        "nodes": {},
        "relationships": {},
        "alias_map": {}
    }

    try:
        # Connect using the globally imported Neo4jGraph
        graph = Neo4jGraph(
            url=NEO4J_URI, 
            username=NEO4J_USER, 
            password=NEO4J_PASSWORD
        )
        # Force refresh to get latest
        graph.refresh_schema()
        
        structured = graph.structured_schema
        # structured keys: 'node_props', 'rel_props', 'relationships'
        
        # Map to our format
        # Nodes
        for label, props in structured.get("node_props", {}).items():
            schema["nodes"][label] = {
                "properties": {p["property"]: p["type"] for p in props}
            }
            
        # Relationships
        rels_map = defaultdict(lambda: {"from": set(), "to": set()})
        for r in structured.get("relationships", []):
            rtype = r["type"]
            rels_map[rtype]["from"].add(r["start"])
            rels_map[rtype]["to"].add(r["end"])
            
        for rtype, data in rels_map.items():
            schema["relationships"][rtype] = {
                "from": list(data["from"]),
                "to": list(data["to"])
            }

        # Build alias map (case-insensitive)
        for n in schema["nodes"]:
            schema["alias_map"][normalize(n)] = {
                "canonical": n,
                "type": "node"
            }

        for r in schema["relationships"]:
            schema["alias_map"][normalize(r)] = {
                "canonical": r,
                "type": "relationship"
            }
        
    except Exception as e:
        print(f"Error extracting schema from DB: {e}")
        return schema

    return schema

# =========================================================
# ENTITY RESOLUTION (SCHEMA-DRIVEN)
# =========================================================
def resolve_entities(question: str, alias_map: Dict):
    entities = []
    tokens = re.findall(r"[A-Za-z0-9\-]+", question)

    if not alias_map:
        return []

    for t in tokens:
        match, score = fuzzy_match(t, alias_map.keys())
        if score >= FUZZY_THRESHOLD:
            entities.append({
                "token": t,
                "canonical": alias_map[match]["canonical"],
                "type": alias_map[match]["type"],
                "confidence": score
            })
    return entities

# =========================================================
# INTENT DETECTION
# =========================================================
def is_path_reasoning(q):
    return any(k in q.lower() for k in [
        "explain how", "how does", "leads to",
        "results in", "path from", "relationship between"
    ])

# =========================================================
# SCHEMA-AWARE PROMPT BUILDER
# =========================================================
def build_schema_prompt(schema: Dict) -> str:
    lines = [
        "You are an expert Neo4j Cypher generator.",
        "You MUST use ONLY the schema below.",
        "Do NOT invent labels, relationships, or properties.",
        "",
        "### Nodes:"
    ]

    for n, info in schema["nodes"].items():
        props = ", ".join(info["properties"].keys())
        lines.append(f"- {n}({props})")

    lines.append("\n### Relationships:")
    for r, info in schema["relationships"].items():
        from_nodes = info.get("from", [])
        to_nodes = info.get("to", [])
        # Simplify display
        for f in from_nodes:
            for t in to_nodes:
                 lines.append(f"- ({f})-[:{r}]->({t})")

    lines.extend([
        "",
        "### Rules:",
        "- Use case-insensitive string matching",
        "- Limit traversal depth to <= 4",
        "- Prefer properties with names like name, title, id",
        "- Return node ids and source metadata if present",
        "- Output ONLY Cypher"
    ])

    return "\n".join(lines)

# =========================================================
# CYPHER GENERATION (LLM)
# =========================================================
def generate_cypher(question: str, entities: List[Dict], schema: Dict):
    system_prompt = build_schema_prompt(schema)

    entity_hint = (
        "Resolved entities:\n" +
        "\n".join(
            f"- {e['token']} → {e['canonical']} ({e['type']})"
            for e in entities
        )
        if entities else "No resolved entities."
    )

    user_prompt = f"""
Question:
{question}

{entity_hint}

Generate the Cypher query.
"""

    return call_inference_api(system_prompt, user_prompt)

# =========================================================
# SANDBOX + EXECUTION
# =========================================================
class Sandbox:
    def validate(self, cypher: str):
        if not cypher:
            return False, "Empty Cypher"

        if any(w in cypher.lower() for w in [
            "create", "merge", "delete", "set", "drop", "detach"
        ]):
            return False, "Write operations blocked"

        try:
            with driver.session() as s:
                s.run("EXPLAIN " + cypher)
            return True, "OK"
        except Exception as e:
            return False, str(e)

    def run(self, cypher: str):
        try:
            with driver.session() as s:
                return [r.data() for r in s.run(cypher)]
        except Exception as e:
            print(f"Run Error: {e}")
            return []

# =========================================================
# PATH EXPLANATION + CITATIONS
# =========================================================
def explain_path(rows):
    steps, citations = [], []
    if not rows: return {"explanation": "No results", "citations": []}

    for r in rows:
        p = r.get("p")
        if not p:
            continue
        
        # Check if p is a path object
        if hasattr(p, "nodes"):
            nodes = p.nodes
        else:
            nodes = p

        for n in nodes:
            # Check if n is a node object
            labels = list(n.labels) if hasattr(n, "labels") else ["Node"]
            name = n.get("name", str(id(n))) if hasattr(n, "get") else str(n)
            
            steps.append(f"{labels[0]}({name})")
            
            if hasattr(n, "get") and n.get("source_doc"):
                citations.append({
                    "node_id": n.id,
                    "label": labels[0],
                    "document": n.get("source_doc"),
                    "page": n.get("source_page"),
                    "section": n.get("source_section")
                })

    return {
        "explanation": " → ".join(steps),
        "citations": citations
    }

# =========================================================
# LANGGRAPH AGENT
# =========================================================
# Use standard dict for potentially dynamic state
State = dict
graph = StateGraph(dict)

# Define Nodes
def schema_node(s):
    # s is the current state dict
    print(f"DEBUG: schema_node input keys: {list(s.keys())}")
    s["schema"] = extract_schema()
    print(f"DEBUG: schema_node output keys: {list(s.keys())}")
    return s

def resolve_node(s):
    print(f"DEBUG: resolve_node input keys: {list(s.keys())}")
    if "question" not in s:
        print("CRITICAL ERROR: 'question' key missing in resolve_node state!")
        
    s["entities"] = resolve_entities(
        s["question"], s["schema"]["alias_map"]
    )
    return s

def generate_node(s):
    s["cypher"] = generate_cypher(
        s["question"], s["entities"], s["schema"]
    )
    return s

def validate_node(s):
    ok, msg = Sandbox().validate(s.get("cypher"))
    s["valid"] = ok
    s["validation_msg"] = msg
    return s

def execute_node(s):
    if s.get("valid"):
        rows = Sandbox().run(s["cypher"])
        s["rows"] = rows
        if is_path_reasoning(s["question"]):
            s["path_answer"] = explain_path(rows)
    else:
        s["rows"] = []
    return s

graph.add_node("schema", schema_node)
graph.add_node("resolve", resolve_node)
graph.add_node("generate", generate_node)
graph.add_node("validate", validate_node)
graph.add_node("execute", execute_node)

graph.add_edge("schema", "resolve")
graph.add_edge("resolve", "generate")
graph.add_edge("generate", "validate")
graph.add_edge("validate", "execute")
graph.add_edge("execute", END)

graph.set_entry_point("schema")

agent = graph.compile()

# =========================================================
# PUBLIC API
# =========================================================
def ask(question: str):
    print(f"DEBUG: ask() called with q='{question}'")
    initial_state = {"question": question}
    print(f"DEBUG: Initial state: {initial_state}")
    
    try:
        out = agent.invoke(initial_state)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"error": str(e)}

    # Confidence
    entities = out.get("entities", [])
    if entities:
        entity_conf = (
            sum(e["confidence"] for e in entities) / len(entities)
        )
    else:
        entity_conf = 0.5 
        
    confidence = round(entity_conf, 3)
    print(f"DEBUG: Confidence: {confidence}")

    if confidence < CONFIDENCE_THRESHOLD:
        return {
            "clarification_needed": True,
            "entities": entities,
            "message": "Please clarify entities or intent."
        }
        
    # Check for path answer
    if "path_answer" in out:
        return {
            "answer": out["path_answer"]["explanation"],
            "confidence": confidence,
            "citations": out["path_answer"]["citations"]
        }

    return {
        "question": question,
        "cypher": out.get("cypher"),
        "confidence": confidence,
        "results": out.get("rows", [])
    }

# =========================================================
# RUN
# =========================================================
if __name__ == "__main__":
    q = "How do i order 7m?"
    print(json.dumps(ask(q), indent=2))
