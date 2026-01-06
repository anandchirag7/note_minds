try:
    from langchain.tools import tool
except ImportError:
    from langchain_core.tools import tool

from rag_implement.chains.vector_graph_chain import get_results

@tool("vector-graph-tool")
def vector_graph_tool(query: str) -> str:
    """
    Useful when answer requires finding specific information about companies, managers, or entities
    mentioned in the text, where the text content alone might be ambiguous.
    Use this to get context-aware answers.
    Do not call this tool more than once.
    """
    return get_results(query)
