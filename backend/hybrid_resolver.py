import sys
import os
import json
import argparse
from typing import List, Dict

# Adjust path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from rag_implement.config import get_llm
from langchain_core.messages import HumanMessage, SystemMessage

# Import retrievers
# Note: These imports assume the files are in the same directory (backend/)
# We might need to handle potential import side-effects if they have top-level code not protected by if __name__ == main
try:
    from enterprise_nl_to_cypher_resolver import resolver as graph_resolver
    from enterprise_pgvector_resolver import search_pgvector
except ImportError as e:
    print(f"Import Error: {e}")
    sys.exit(1)

import concurrent.futures
import time

def run_graph_search(question: str):
    print("\n[Thread] Starting Graph Retrieval...")
    start = time.time()
    context = ""
    try:
        # invoke the LangGraph agent
        initial_state = {
        "question": question,
        "confidence": 1.0
    }
        graph_state = graph_resolver.invoke(initial_state)
        graph_data = graph_state.get("raw_result", [])
        graph_cypher = graph_state.get("cypher", "")
        
        print(f"DEBUG: Generated Cypher: {graph_cypher}")
        print(f"DEBUG: Graph Results Found: {len(graph_data)} rows")
        
        if graph_data:
            context = json.dumps(graph_data, indent=2, default=str)
        else:
            context = "No direct graph matches found."
    except Exception as e:
        print(f"Graph Retrieval Failed: {e}")
        context = f"Error querying graph: {e}"
    
    print(f"[Thread] Graph Retrieval finished in {time.time() - start:.2f}s")
    return context

def run_vector_search(question: str):
    print("\n[Thread] Starting Vector Retrieval...")
    start = time.time()
    context = ""
    try:
        vector_chunks = search_pgvector(question, limit=3) # Retrieve top 3 chunks
        print(f"DEBUG: Vector Results Found: {len(vector_chunks)} chunks")
        
        v_texts = []
        for i, c in enumerate(vector_chunks):
            # Format: [Source] Content (Similarity)
            meta = c.get('metadata') or {}
            source = meta.get('filename') or c.get('title') or c.get('doc_id') or "Unknown"
            v_texts.append(f"[Chunk {i+1} | Source: {source} | Sim: {c.get('similarity',0):.3f}]\n{c.get('content')}")
            
        context = "\n\n".join(v_texts) if v_texts else "No vector matches found."
    except Exception as e:
        print(f"Vector Retrieval Failed: {e}")
        context = f"Error querying vector store: {e}"
        
    print(f"[Thread] Vector Retrieval finished in {time.time() - start:.2f}s")
    return context

def run_hybrid_search(question: str, style: str = "medium"):
    print(f"DEBUG: Starting Parallel Hybrid Search for: '{question}' (Style: {style})")
    total_start = time.time()
    
    graph_context = ""
    vector_context = ""

    # Execute in parallel
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        future_graph = executor.submit(run_graph_search, question)
        future_vector = executor.submit(run_vector_search, question)
        
        # Wait for results
        graph_context = future_graph.result()
        vector_context = future_vector.result()

    print(f"\n--- Parallel Retrieval Complete in {time.time() - total_start:.2f}s ---")

    # 3. Hybrid Synthesis
    print("\n--- [3] Hybrid Synthesis (LLM) ---")
    
    # Map style to prompt instructions
    style_map = {
        "direct": "Provide a direct, one-line answer.",
        "short": "Provide a short summary, approximately 100 words.",
        "medium": "Provide a medium-length explanation, approximately 100-300 words.",
        "long": "Provide a long explanation, approximately 300-500 words.",
        "detailed": "Provide a detailed, comprehensive report, approximately 600-1000 words."
    }
    
    length_instruction = style_map.get(style, style_map["medium"])
    
    final_prompt = f"""
    You are an expert assistant with access to a hybrid knowledge base (Graph Database + Vector Search).
    Answer the user's question using the provided context.
    
    If the Graph Data provides specific structured info (like specific relationships, counts, or IDs), prioritize it.
    If the Vector Search provides descriptive text or semantic details, use it to enrich the answer.
    
    Question: {question}
    
    === GRAPH DATA (Structured) ===
    {graph_context}
    
    === VECTOR DATA (Unstructured Text) ===
    {vector_context}
    
    Instructions:
    - {length_instruction}
    - Synthesize a complete answer.
    - Cite sources if available (e.g. from Vector chunk metadata or Graph node properties).
    - If the info is conflicting, mention the discrepancy.
    - If no relevant info is found in either source, say so.
    """
    
    llm = get_llm()
    response = llm.invoke([
        SystemMessage(content="You are a helpful hybrid RAG assistant."),
        HumanMessage(content=final_prompt)
    ])
    
    return response.content

def main():
    parser = argparse.ArgumentParser(description="Hybrid RAG Resolver")
    parser.add_argument("question", help="The natural language question")
    parser.add_argument("--style", 
        choices=["direct", "short", "medium", "long", "detailed"], 
        default="medium",
        help="Desired answer length/style"
    )
    args = parser.parse_args()
    
    print("=" * 60)
    print(f"HYBRID QUERY: {args.question}")
    print(f"STYLE: {args.style}")
    print("=" * 60)
    
    answer = run_hybrid_search(args.question, style=args.style)
    
    print("\n" + "=" * 60)
    print("FINAL HYBRID ANSWER:")
    print("-" * 60)
    print(answer)
    print("=" * 60)

if __name__ == "__main__":
    main()
