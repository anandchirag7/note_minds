try:
    from langchain.tools import tool
except ImportError:
    from langchain_core.tools import tool

from rag_implement.chains.vector_chain import get_results

@tool("vector-tool")
def vector_tool(query: str) -> str:
    """
    Useful for general questions about documents or when you need to find text chunks.
    Use this if the question is broad or asking for a summary.
    """
    return get_results(query)
