import os
import sys

# Add backend to sys.path to ensure we can import from existing services/db
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Import adapter classes (will be created in llm_adapter.py)
# from rag_implement.llm_adapter import CustomNoteMindsChat, CustomNoteMindsEmbeddings
# We'll import these inside the functions to avoid circular imports during init if needed, 
# or just assume they will be there.

def get_llm():
    from rag_implement.llm_adapter import CustomNoteMindsChat
    return CustomNoteMindsChat()

def get_embeddings():
    from rag_implement.llm_adapter import CustomNoteMindsEmbeddings
    return CustomNoteMindsEmbeddings()

def get_neo4j_creds():
    # Attempt to load from environment or fallback to defaults matching other services
    return {
        "url": os.getenv("NEO4J_URI", "bolt://localhost:7687"),
        "username": os.getenv("NEO4J_USER", "neo4j"),
        "password": os.getenv("NEO4J_PASS", "password"),
    }
