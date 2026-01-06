import sys
import os

# Add backend to sys.path
sys.path.append(os.path.abspath(os.path.dirname(__file__)))

from rag_implement.agent import get_rag_response

if __name__ == "__main__":
    print("Testing LangGraph Agent...")
    
    questions = [
        "What is the system trying to do?", # Simple
        "What are the load capacitance values for 7m?", # Requires Tool
    ]
    
    for q in questions[1:2]: # Test the specific RAG question
        print(f"\nQuestion: {q}")
        try:
            answer = get_rag_response(q)
            print(f"Answer: {answer}")
        except Exception as e:
            print(f"Error: {e}")
            import traceback
            traceback.print_exc()