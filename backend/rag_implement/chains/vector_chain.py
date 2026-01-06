try:
    # Try standard location
    from langchain.chains import RetrievalQA
except ImportError:
    try:
        # Try community location
        from langchain_community.chains import RetrievalQA
    except ImportError:
        try:
            # Fallback to Source chain if standard QA not found, aliasing it
            from langchain.chains import RetrievalQAWithSourcesChain as RetrievalQA
        except ImportError:
            try:
                from langchain_community.chains import RetrievalQAWithSourcesChain as RetrievalQA
            except ImportError:
                RetrievalQA = None
                print("Error: Could not import RetrievalQA or RetrievalQAWithSourcesChain.")

try:
    from langchain.prompts import PromptTemplate
except ImportError:
    from langchain_core.prompts import PromptTemplate


from rag_implement.config import get_llm
from rag_implement.retrievers.postgres_retriever import PostgresRetriever

VECTOR_PROMPT_TEMPLATE = """You are a helpful assistant answering questions based on the provided context.
Use only the context below to answer. If you don't know, say you don't know.

Context:
{summaries}

Question: {question}
Answer:"""

VECTOR_PROMPT = PromptTemplate(
    template=VECTOR_PROMPT_TEMPLATE, input_variables=["summaries", "question"]
)

def get_vector_chain():
    llm = get_llm()
    retriever = PostgresRetriever(k=5)
    
    # Using RetrievalQAWithSourcesChain "stuff" type
    # Note: 'stuff' chain uses 'summaries' variable in some versions or 'context'. 
    # Providing a custom generic chain setup might be safer if specific prompts are needed.
    
    chain = RetrievalQA.from_chain_type(
        llm=llm,
        chain_type="stuff",
        retriever=retriever,
        return_source_documents=True,
        # chain_type_kwargs={"prompt": VECTOR_PROMPT} # Optional: customize prompt
    )
    return chain

def get_results(question: str) -> str:
    """
    Entry point for the Vector Tool.
    """
    chain = get_vector_chain()
    res = chain.invoke({"question": question})
    
    # Format result roughly matching rag-demo's output style
    answer = res.get("answer", "")
    sources = res.get("sources", "")
    
    if sources:
        answer += f"\n\nSources: {sources}"
        
    return answer
