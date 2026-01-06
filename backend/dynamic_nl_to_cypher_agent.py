import json, re, math, os
from typing import Dict, List, Any
from collections import defaultdict
from langchain_neo4j import Neo4jGraph
from neo4j import GraphDatabase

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

CONFIDENCE_THRESHOLD = 0.6
FUZZY_THRESHOLD = 0.75
MAX_HOPS = 4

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
# ENTITY RESOLUTION (SCHEMA-DRIVEN)
# =========================================================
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
# PROMPT BUILDER (CRITICAL PART)
# =========================================================
def build_schema_prompt(schema: Dict) -> str:
    lines = [
        "You are an expert Neo4j Cypher generator.",
        "You MUST use ONLY the following schema.",
        "Do NOT invent labels, relationships, or properties.",
        "",
        "### Nodes:"
    ]

    nodes = schema.get("nodes", {})
    for label, info in nodes.items():
        props = ", ".join(info.get("properties", {}).keys())
        lines.append(f"- {label}({props})")

    lines.append("\n### Relationships:")
    rels = schema.get("relationships", {})
    for rel, info in rels.items():
        for f in info.get("from", []):
            for t in info.get("to", []):
                lines.append(f"- ({f})-[:{rel}]->({t})")

    lines.extend([
        "",
        "### CRITICAL RULE: KEYWORD SEARCH ONLY",
        "You MUST NOT search for the exact full sentence. You MUST extract keywords.",
        "",
        "#### Incorrect (Do NOT do this):",
        "Question: 'How do I order 7m?'",
        "Cypher: `... WHERE toLower(c.text) CONTAINS 'how do i order 7m' ...` (WRONG - too specific)",
        "",
        "#### Correct (DO this):",
        "Question: 'How do I order 7m?'",
        "Cypher: `... WHERE toLower(c.text) CONTAINS 'order' AND toLower(c.text) CONTAINS '7m' ...` (CORRECT - finds chunks containing both words)",
        "",
        "### Rules:",
        "1. **Split Keywords**: Break the user's question into distinct significant terms.",
        "2. **Boolean Logic**: Use `AND` to combine keywords. E.g., `CONTAINS 'term1' AND CONTAINS 'term2'`.",
        "3. **Ignore Stop Words**: Do not include 'how', 'do', 'i', 'the', 'is', 'for' in your query.",
        "4. **Case Insensitivity**: Use `toLower(c.text)` and lowercase keywords.",
        "5. **Return Data**: Return relevant node properties, IDs, and source metadata.",
        "6. Output ONLY valid Cypher code. No markdown, no explanations.",
    ])

    return "\n".join(lines)


# =========================================================
# KEYWORD EXTRACTION (LLM-DRIVEN)
# =========================================================
def extract_keywords_llm(question: str) -> List[str]:
    system_prompt = (
        "You are an expert search query optimizer.\n"
        "Your goal is to extract the most relevant search keywords from the user's question.\n"
        "Rules:\n"
        "1. Remove stop words (how, do, i, the, a, is, for, etc.).\n"
        "2. Normalize terms (lowercase).\n"
        "3. Correct common spelling errors (e.g., 'maine' -> 'main').\n"
        "4. Expand common abbreviations (e.g., 'temp' -> 'temperature', 'min' -> 'minimum').\n"
        "5. Keep specific identifiers (e.g., '7m', 'iso-123').\n"
        "6. Output ONLY a JSON list of strings. Example: [\"order\", \"7m\"]\n"
    )
    
    user_prompt = f"Question: {question}\n\nExtract keywords as JSON:"
    
    response = call_inference_api(system_prompt, user_prompt)
    
    try:
        # Simple parsing for list
        if "[" in response and "]" in response:
            start = response.find("[")
            end = response.rfind("]") + 1
            json_str = response[start:end]
            keywords = json.loads(json_str)
            if isinstance(keywords, list):
                return [str(k) for k in keywords]
    except Exception as e:
        print(f"Keyword Extraction Error: {e}")
        
    # Fallback: simple split
    cleaned = re.sub(r"[^a-z0-9\s]", "", question.lower())
    return [w for w in cleaned.split() if w not in ["how", "do", "i", "the", "a", "is"]]

# =========================================================
# CYPHER GENERATION (LLM-DRIVEN)
# =========================================================
def generate_cypher_llm(question: str, entities: List[Dict], keywords: List[str], schema: Dict):
    system_prompt = build_schema_prompt(schema)

    entity_hint = (
        "Resolved entities:\n" +
        "\n".join(
            f"- {e['token']} → {e['canonical']} ({e['type']})"
            for e in entities
        )
        if entities else "No resolved entities."
    )
    
    keyword_hint = f"Verified Keywords: {json.dumps(keywords)}"

    user_prompt = f"""
Question:
{question}

{entity_hint}

{keyword_hint}

Generate the best Cypher query to answer the question using the provided keywords.
Use `toLower(c.text) CONTAINS 'keyword'` for each keyword.
"""

    cypher = call_inference_api(system_prompt, user_prompt)
    return cypher

# =========================================================
# SANDBOX + GUARDRAILS
# =========================================================
class Sandbox:
    def __init__(self):
        self.driver = GraphDatabase.driver(
            NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)
        )

    def validate(self, cypher: str):
        if not cypher:
            return False, "Empty Cypher"

        # Strict keyword check with word boundaries
        forbidden = ["create", "merge", "delete", "set", "drop", "detach", "remove"]
        if any(re.search(rf"\b{w}\b", cypher.lower()) for w in forbidden):
            return False, "Write operations blocked"

        try:
            with self.driver.session() as s:
                s.run("EXPLAIN " + cypher)
            return True, "OK"
        except Exception as e:
            return False, str(e)

    def execute(self, cypher: str):
        try:
            with self.driver.session() as s:
                return [r.data() for r in s.run(cypher)]
        except Exception as e:
            print(f"Execute Error: {e}")
            return []

# =========================================================
# PATH EXPLANATION + CITATIONS
# =========================================================
def extract_citations(rows):
    citations = []
    if not rows: return citations
    
    for r in rows:
        for v in r.values():
            if isinstance(v, dict) and "source_doc" in v:
                citations.append({
                    "document": v.get("source_doc"),
                    "page": v.get("source_page"),
                    "section": v.get("source_section")
                })
            # Also handle Node objects if returned directly
            elif hasattr(v, "get"): 
                 doc = v.get("source_doc")
                 if doc:
                     citations.append({
                        "document": doc,
                        "page": v.get("source_page"),
                        "section": v.get("source_section")
                     })
    return citations

# =========================================================
# LANGGRAPH AGENT
# =========================================================
from typing import TypedDict

class State(TypedDict):
    question: str
    schema: Dict
    entities: List[Dict]
    keywords: List[str]
    cypher: str
    valid: bool
    rows: List[Dict]
    citations: List[Dict]
    validation_msg: str

# Define Nodes
def schema_node(s):
    s["schema"] = extract_schema()
    print(f"DEBUG: Schema: {s['schema']}")
    return s

def resolve_node(s):
    print(f"DEBUG: resolve_node input keys: {list(s.keys())}")
    s["entities"] = resolve_entities(s["question"], s.get("schema", {}).get("alias_map", {}))
    return s

def extract_node(s):
    s["keywords"] = extract_keywords_llm(s["question"])
    print(f"DEBUG: Extracted Keywords: {s['keywords']}")
    return s

def generate_node(s):
    s["cypher"] = generate_cypher_llm(
        s["question"], s.get("entities", []), s.get("keywords", []), s.get("schema", {})
    )
    return s

def validate_node(s):
    ok, msg = Sandbox().validate(s.get("cypher"))
    s["valid"] = ok
    s["validation_msg"] = msg
    return s

def execute_node(s):
    if s.get("valid"):
        s["rows"] = Sandbox().execute(s["cypher"])
        s["citations"] = extract_citations(s["rows"])
    else:
        s["rows"] = []
        s["citations"] = []
    return s

# Build Graph
graph = StateGraph(State)

graph.add_node("schema", schema_node)
graph.add_node("resolve", resolve_node)
graph.add_node("extract", extract_node)
graph.add_node("generate", generate_node)
graph.add_node("validate", validate_node)
graph.add_node("execute", execute_node)

graph.add_edge("schema", "resolve")
graph.add_edge("resolve", "extract")
graph.add_edge("extract", "generate")
graph.add_edge("generate", "validate")
graph.add_edge("validate", "execute")
graph.set_entry_point("schema")
graph.add_edge("execute", END)

agent = graph.compile()

# =========================================================
# PUBLIC API
# =========================================================
def ask(question: str):
    try:
        out = agent.invoke({"question": question})
    except Exception as e:
        return {"error": str(e)}

    # Confidence calculation
    entities = out.get("entities", [])
    if entities:
        entity_conf = (
            sum(e["confidence"] for e in entities) / len(entities)
        )
    else:
        entity_conf = 0.5 # Default if no entities found but maybe semantic search works

    confidence = round(entity_conf, 3)

    return {
        "question": question,
        "cypher": out.get("cypher"),
        "confidence": confidence,
        "results": out.get("rows", []),
        "citations": out.get("citations", []),
        "validation_msg": out.get("validation_msg")
    }

# =========================================================
# RUN
# =========================================================
if __name__ == "__main__":
    q = "what is the min temp for 7m?"
    print(json.dumps(ask(q), indent=2))
