try:
    from langchain.tools import tool
except ImportError:
    from langchain_core.tools import tool

from rag_implement.chains.graph_cypher_chain import get_results

@tool("graph-cypher-tool")
def graph_cypher_tool(query: str) -> str:
    """
    Useful when answering questions about relationships, counting entities, or structural graph queries.
    e.g. "How many pages mention X?" or "What documents are related to Y?".
    Use full question as input.
    """
    return get_results(query)
