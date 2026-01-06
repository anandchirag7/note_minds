try:
    from langchain_community.chains.graph_qa.cypher import GraphCypherQAChain
except ImportError:
    try:
        from langchain_community.chains.graph_qa.cypher import GraphCypherQAChain
    except ImportError:
        print("Error: Could not import GraphCypherQAChain.")

from langchain_community.graphs import Neo4jGraph
try:
    from langchain.prompts.prompt import PromptTemplate
except ImportError:
    try:
        from langchain.prompts import PromptTemplate
    except ImportError:
        from langchain_core.prompts import PromptTemplate


from rag_implement.config import get_llm, get_neo4j_creds

CYPHER_GENERATION_TEMPLATE = """Task: Generate Cypher statement to query a graph database strictly based on the schema and instructions provided.
Instructions:
1. Use only nodes, relationships, and properties mentioned in the schema.
2. Always enclose the Cypher output inside 3 backticks.
3. Do not add 'cypher' after the backticks.
4. Always do a case-insensitive and fuzzy search for properties. e.g., `toLower(e.name) contains toLower('term')`.
5. Note: The schema uses 'Chunk', 'Document', 'Entity', 'Page'.
6. Relationship types: 'MENTIONS', 'CONTAINS', 'HAS_PARAMETER', 'RELATES_TO'.

Schema:
{schema}

The question is:
{question}
"""



CYPHER_GENERATION_PROMPT = PromptTemplate(
    input_variables=["schema", "question"], template=CYPHER_GENERATION_TEMPLATE
)



def get_graph_chain():
    llm = get_llm()
    creds = get_neo4j_creds()
    
    graph = Neo4jGraph(
        url=creds["url"],
        username=creds["username"],
        password=creds["password"]
    )
    
    # Refresh schema to ensure we know the latest nodes
    # graph.refresh_schema() 
    
    chain = GraphCypherQAChain.from_llm(
        cypher_llm=llm,
        qa_llm=llm,
        graph=graph,
        verbose=True,
        cypher_prompt=CYPHER_GENERATION_PROMPT,
        validate_cypher=True,
        return_intermediate_steps=True
    )
    return chain

def get_results(question: str) -> str:
    chain = get_graph_chain()
    
    # 1. Print the Prompt that WILL be sent to the LLM
    # We reconstruct it manually to show what LangChain does internally
    print("this is the schema")
    try:
        schema_str = chain.graph.schema
        final_prompt = CYPHER_GENERATION_PROMPT.format(schema=schema_str, question=question)
        print("\n" + "="*40)
        print("FINAL PROMPT SENT TO LLM FOR CYPHER GEN:")
        print("="*40)
        print(final_prompt)
        print("="*40 + "\n")
    except Exception as e:
        print(f"Could not print final prompt: {e}")

    try:
        res = chain.invoke({"query": question})
        
        # 2. Print the Generated Cypher from intermediate_steps
        # intermediate_steps is usually a list or dict depending on the chain type,
        # For GraphCypherQAChain with return_intermediate_steps=True, 
        # it returns a dict with 'query' key in intermediate_steps or a list of tuples.
        # Let's inspect it carefully. 
        # Usually it is a list of steps. The first step for this chain is the cypher generation.
        
        intermediate_steps = res.get("intermediate_steps", [])
        if intermediate_steps:
             # Typically it's a list [(cypher_query, context_result), ...] or similar
             # But let's just print the whole thing selectively
             for step in intermediate_steps:
                 if isinstance(step, dict) and "query" in step:
                      print("GENERATED CYPHER:", step["query"])
                 elif isinstance(step, str): 
                      # Sometimes it might be just the cypher string?
                      # LangChain implementation varies.
                      # Standard GraphCypherQAChain:
                      # intermediate_steps = [ { "query": generated_cypher }, { "context": ... } ]
                      pass
        
        # Actually checking LangChain source: 
        # It adds {"query": generated_cypher} to intermediate_steps
        
        print("\n" + "="*40)
        print("GENERATED CYPHER AND INTERMEDIATE STEPS:")
        print("="*40)
        # Safely printing
        for i, step in enumerate(intermediate_steps):
            print(f"Step {i}: {step}")
        print("="*40 + "\n")

        return res.get("result", "No answer found.")
    except Exception as e:
        return f"Error executing Graph Cypher Chain: {str(e)}"
