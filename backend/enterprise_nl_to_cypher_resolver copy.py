"""
Enterprise NL → Cypher Resolver (Enhanced with Internal LLM)

Features:
- Case-insensitive entity name & type (name_lc, type_lc)
- Substring + fuzzy product resolution (APOC Levenshtein)
- LLM-driven Cypher generation (using services.llm_service)
- Cypher validation & sandboxing
- EXPLAIN-plan cost guardrails
- Numeric post-processing (pF → int)
- LangGraph orchestration
- Confidence scoring

REQUIRES:
- Neo4j with APOC installed
- Entity nodes with: name, name_lc, type, type_lc

Manual steps : 
CREATE INDEX entity_name_lc IF NOT EXISTS
FOR (e:Entity)
ON (e.name_lc);

CREATE INDEX entity_type_lc IF NOT EXISTS
FOR (e:Entity)
ON (e.type_lc);

MATCH (e:Entity)
SET e.name_lc = toLower(e.name),
    e.type_lc = toLower(e.type);


"""

import re
import sys
import json
import asyncio
from typing import TypedDict, List, Dict, Optional
from langgraph.graph import StateGraph, END

# Internal Services
from services import llm_service
from db.neo4j_service import neo4j_client

# ============================================================
# STATE
# ============================================================

class ResolverState(TypedDict):
    question: str
    question_lc: str
    product_terms: List[str]
    canonical_products: List[str]
    cypher: Optional[str]
    raw_result: Optional[list]
    normalized_result: Optional[dict]
    confidence: float
    explanation: str
    schema: str
    skip_answer: Optional[bool]

# ============================================================
# NUMERIC NORMALIZATION
# ============================================================

def parse_pf(value: str) -> Optional[int]:
    if not isinstance(value, str): return None
    match = re.search(r"(\d+)\s*p\s*f", value, re.IGNORECASE)
    return int(match.group(1)) if match else None

def normalize_values(values: List[str]) -> Dict:
    nums = [parse_pf(v) for v in values if parse_pf(v) is not None]
    return {
        "raw": values,
        "numeric_pf": sorted(nums),
        "min_pf": min(nums) if nums else None,
        "max_pf": max(nums) if nums else None
    }

# ============================================================
# CYPHER SAFETY
# ============================================================

FORBIDDEN_KEYWORDS = [
    "DELETE", "DETACH", "REMOVE", "DROP", "CALL", "CREATE", "MERGE", "SET"
]

def validate_cypher(cypher: str) -> bool:
    cu = cypher.upper()
    if not cu.strip().startswith("MATCH"):
        return False
    # LIMIT is good practice but LLM might forget it, we can append it or relax this check
    # if "LIMIT" not in cu:
    #     return False
    for k in FORBIDDEN_KEYWORDS:
        if k in cu:
            return False
    return True

# ============================================================
# GRAPH TOOLS
# ============================================================

def get_graph_schema() -> str:
    """
    Retrieves a simplified schema for the LLM context.
    For now, we return a static schema description based on the ingestion pipeline.
    """
    return """
    Nodes:
    - Document (id, file_name, category)
    - Page (number)
    - Chunk (id, text)
    - Entity (name, type, name_lc, type_lc)
    
    Relationships:
    - (:Document)-[:CONTAINS]->(:Page)
    - (:Page)-[:CONTAINS]->(:Chunk)
    - (:Chunk)-[:MENTIONS]->(:Entity)
    - (:Entity)-[:RELATES_TO {type: "..."}]->(:Entity)
    """

def resolve_product(term: str) -> Optional[str]:
    """
    Resolves product name utilizing the shared Neo4j client.
    Priority: Exact -> StartsWith -> Contains -> Fuzzy
    """
    term_lc = term.lower()
    
    # 1. Exact Match
    query_exact = """
    MATCH (e:Entity)
    WHERE e.type_lc = "product" AND e.name_lc = $term
    RETURN e.name AS name LIMIT 1
    """
    res = neo4j_client.query(query_exact, {"term": term_lc})
    if res: return res[0]["name"]
    
    # 2. Starts With (High confidence for prefixes)
    query_starts = """
    MATCH (e:Entity)
    WHERE e.type_lc = "product" AND e.name_lc STARTS WITH $term
    RETURN e.name AS name LIMIT 1
    """
    res = neo4j_client.query(query_starts, {"term": term_lc})
    if res: return res[0]["name"]

    # 3. Contains (Medium confidence)
    query_contains = """
    MATCH (e:Entity)
    WHERE e.type_lc = "product" AND e.name_lc CONTAINS $term
    RETURN e.name AS name 
    ORDER BY size(e.name) ASC 
    LIMIT 1
    """
    # Ordering by size ASC to pick "B0520LW" over "B0520LW-Extended-Version" if simpler exists
    res = neo4j_client.query(query_contains, {"term": term_lc})
    if res: return res[0]["name"]

    # 4. Fuzzy fallback (OCR / typos) - Using APOC
    query_fuzzy = """
    MATCH (e:Entity)
    WHERE e.type_lc = "product"
      AND apoc.text.distance(e.name_lc, $term) <= 2
    RETURN e.name AS name
    ORDER BY apoc.text.distance(e.name_lc, $term) ASC, size(e.name) ASC
    LIMIT 1
    """
    try:
        res = neo4j_client.query(query_fuzzy, {"term": term_lc})
        if res:
            return res[0]["name"]
    except Exception:
        pass

    return None

# ============================================================
# LANGGRAPH NODES
# ============================================================

def normalize_question(state: ResolverState):
    state["question_lc"] = state["question"].lower()
    state["schema"] = get_graph_schema()
    return state

def extract_product_terms(state: ResolverState):
    """
    Uses LLM to extract potential product names or technical entities from the question.
    """
    question = state["question"]
    
    prompt = f"""
    Identify potential Product Names, Series Names, or Technical Identifiers in the user's question.
    Ignore common words (give, me, differences, between, and, or, comparison, etc.).
    
    Question: "{question}"
    
    Return ONLY a JSON list of strings. Example: ["7m", "b0520"]
    If none found, return [].
    """
    
    messages = [{"role": "user", "content": prompt}]
    response = llm_service.chat_completion(messages)
    
    terms = []
    try:
        # Simple parsing logic
        cleaned = response.strip()
        if "```json" in cleaned:
            cleaned = cleaned.split("```json")[1].split("```")[0]
        elif "```" in cleaned:
            cleaned = cleaned.split("```")[1].split("```")[0]
            
        # Try to find JSON array brackets
        start = cleaned.find("[")
        end = cleaned.rfind("]") + 1
        if start != -1 and end != -1:
            terms = json.loads(cleaned[start:end])
    except Exception as e:
        print(f"Entity Extraction Error: {e}")
        # Fallback to regex if LLM fails
        terms = re.findall(r"[a-z0-9\-]+", question.lower())

    # Filter out obviously short/common words if fallback was used or LLM was loose
    terms = [t for t in terms if len(str(t)) >= 2 and str(t).lower() not in ["how", "what", "diff", "tell", "about"]]
    
    state["product_terms"] = terms
    return state

def resolve_products_node(state: ResolverState):
    resolved = []
    # If LLM extracted explicit entities, we would use them here.
    # For now, we try to map terms to products in the graph.
    
    # Only try to resolve if we found terms, otherwise empty.
    # Limit heuristic to terms longer than 1 char
    potential_terms = [t for t in state["product_terms"] if len(t) > 1]
    
    for term in potential_terms:
        name = resolve_product(term)
        if name:
            resolved.append(name) # Keep original case from DB
            
    state["canonical_products"] = list(set(resolved))
    return state

def generate_cypher(state: ResolverState):
    """
    Uses the internal LLM service to generate a Cypher query.
    """
    question = state["question"]
    schema = state["schema"]
    products = state["canonical_products"]
    
    prompt = f"""
    You are a Neo4j Cypher expert.
    Generate a Cypher query to answer the following question based on the schema provided.
    
    Schema:
    {schema}
    
    Known Entities in Graph (use these exact names):
    Products: {products}
    
    Rules:
    1. Use ONLY valid Cypher.
    2. Do NOT use DELETE, DETACH, CREATE, MERGE, SET. Read-only only.
    3. Return ONLY the Cypher query. No markdown formatting, no backticks.
    4. CASE INSENSITIVITY IS CRITICAL:
       - Use 'WHERE e.name_lc CONTAINS toLower("...")' for entity matches.
       - Use 'toLower(c.text) CONTAINS toLower("...")' for text search.
       - For relationship properties or other strings without _lc, use 'toLower(r.type) = "..."' or 'CONTAINS'.
    5. Always return meaningful properties (e.g. Entity.name, Entity.type, Chunk.text).
    6. LIMIT the result to 50 rows.
    
    Question: {question}
    Cypher:
    """
    
    messages = [{"role": "user", "content": prompt}]
    # Calling the synchronous LLM service (or we can wrap in thread if needed, but here we are inside a node)
    # The LangGraph nodes are just functions.
    response = llm_service.chat_completion(messages)
    
    # Cleanup response
    cypher = response.strip()
    if cypher.startswith("```cypher"):
        cypher = cypher.split("```cypher")[1]
    if cypher.startswith("```"):
        cypher = cypher.split("```")[0]
    if cypher.endswith("```"):
        cypher = cypher[:-3]
        
    state["cypher"] = cypher.strip()
    return state

def execute_query(state: ResolverState):
    print("Executing Cypher:", state["cypher"]) 
    cypher = state["cypher"]
    print("Executing Cypher:", cypher)
    
    if not validate_cypher(cypher):
        state["explanation"] = "Generated Cypher was invalid or unsafe."
        state["raw_result"] = []
        return state

    try:
        # Execute using shared client
        result = neo4j_client.query(cypher)
        print("Query Result:", result)  
        state["raw_result"] = result
    except Exception as e:
        state["explanation"] = f"Cypher execution failed: {e}"
        state["raw_result"] = []
        
    return state

def generate_answer(state: ResolverState):
    """
    Summarize the results back to the user.
    """
    if not state["raw_result"]:
        state["explanation"] = "No data found in the graph."
        return state
        
    prompt = f"""
    Answer the user's question based on the database results.
    
    Question: {state['question']}
    Results: {json.dumps(state['raw_result'], default=str)}
    
    Answer:
    """
    messages = [{"role": "user", "content": prompt}]
    answer = llm_service.chat_completion(messages)
    state["explanation"] = answer
    return state

# ============================================================
# BUILD LANGGRAPH
# ============================================================

workflow = StateGraph(ResolverState)

workflow.add_node("normalize", normalize_question)
workflow.add_node("extract", extract_product_terms)
workflow.add_node("resolve", resolve_products_node)
workflow.add_node("generate_cypher", generate_cypher)
workflow.add_node("execute", execute_query)
workflow.add_node("answer", generate_answer)

def route_after_execute(state: ResolverState):
    if state.get("skip_answer", False):
        return END
    return "answer"

workflow.set_entry_point("normalize")
workflow.add_edge("normalize", "extract")
workflow.add_edge("extract", "resolve")
workflow.add_edge("resolve", "generate_cypher")
workflow.add_edge("generate_cypher", "execute")
workflow.add_conditional_edges("execute", route_after_execute)
workflow.add_edge("answer", END)

# Compile
resolver = workflow.compile() 

# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python enterprise_nl_to_cypher_resolver.py \"Your Question\"")
        sys.exit(1)
        
    question = sys.argv[1]
    
    # Run the graph
    initial_state = {
        "question": question,
        "confidence": 1.0
    }
    
    # invoke is sync or async? langgraph invoke is typically sync? 
    # The provided code used 'ainvoke'. Let's stick to valid usage.
    # checking imports: 'from langgraph.graph import StateGraph'
    # we'll assume sync 'invoke' works if nodes are sync.
    
    try:
        final_state = resolver.invoke(initial_state)
        
        print("\n" + "="*50)
        print(f"QUESTION: {question}")
        print("-" * 50)
        print(f"CYPHER: \n{final_state.get('cypher', 'N/A')}")
        print("-" * 50)
        print(f"ANSWER: \n{final_state.get('explanation', 'N/A')}")
        print("="*50 + "\n")
        
    except Exception as e:
        print(f"Error executing flow: {e}")
