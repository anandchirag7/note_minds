from typing import List, Dict
try:
    from langchain.prompts import PromptTemplate
except ImportError:
    from langchain_core.prompts import PromptTemplate

try:
    from langchain_core.documents import Document
except ImportError:
    from langchain.schema import Document
try:
    from langchain_community.graphs import Neo4jGraph
except ImportError:
    try:
         from langchain.graphs import Neo4jGraph
    except ImportError:
         print("Error: Could not import Neo4jGraph.")


from rag_implement.config import get_llm, get_neo4j_creds
from rag_implement.retrievers.postgres_retriever import PostgresRetriever

VECTOR_GRAPH_PROMPT_TEMPLATE = """Task: Answer the question based on the text chunks and their graph context provided below.

Instructions:
1. Answer STRICTLY based on the provided text and graph context.
2. Do not hallucinate.
3. If the answer is not in the text, say you don't know.

Context:
{context}

Question:
{question}

Answer:"""

VECTOR_GRAPH_PROMPT = PromptTemplate(
    input_variables=["context", "question"], template=VECTOR_GRAPH_PROMPT_TEMPLATE
)

def get_neo4j_graph():
    creds = get_neo4j_creds()
    return Neo4jGraph(
        url=creds['url'],
        username=creds['username'],
        password=creds['password']
    )

def get_graph_context(chunk_ids: List[str], graph: Neo4jGraph) -> Dict[str, str]:
    """
    Given a list of chunk IDs, retrieve related entities/context from Neo4j.
    """
    if not chunk_ids:
        return {}
        
    # Cypher to find entities mentioned in these chunks
    # Assumes Chunk {id: ...} -[:MENTIONS]-> (Entity)
    query = """
    MATCH (c:Chunk)
    WHERE c.id IN $chunk_ids
    OPTIONAL MATCH (c)-[:MENTIONS]->(e:Entity)
    RETURN c.id as chunk_id, collect(e.name + ' (' + e.type + ')') as entities
    """
    
    data = graph.query(query, params={"chunk_ids": chunk_ids})
    
    context_map = {}
    for record in data:
        c_id = record['chunk_id']
        entities = record['entities']
        context_string = ""
        if entities:
            context_string = f"Related Entities: {', '.join(entities)}"
        context_map[c_id] = context_string
        
    return context_map

def get_results(question: str) -> str:
    # 1. Retrieve Chunks from Postgres
    retriever = PostgresRetriever(k=5)
    docs = retriever.get_relevant_documents(question)
    
    if not docs:
        return "No relevant documents found."
        
    # 2. Extract Chunk IDs
    chunk_ids = [doc.metadata.get("chunk_id") for doc in docs if doc.metadata.get("chunk_id")]
    
    # 3. Retrieve Graph Context from Neo4j
    graph = get_neo4j_graph()
    graph_context_map = get_graph_context(chunk_ids, graph)
    
    # 4. Combine Text + Graph Context
    combined_context = []
    for doc in docs:
        c_id = doc.metadata.get("chunk_id")
        text = doc.page_content
        g_ctx = graph_context_map.get(c_id, "")
        
        entry = f"Content: {text}\n{g_ctx}"
        combined_context.append(entry)
        
    full_context_str = "\n---\n".join(combined_context)
    
    # 5. Generate Answer with LLM
    llm = get_llm()
    chain = VECTOR_GRAPH_PROMPT | llm
    
    res = chain.invoke({"context": full_context_str, "question": question})
    
    # Handle response types (Direct string or AIMessage)
    if hasattr(res, 'content'):
        return res.content
    return str(res)
