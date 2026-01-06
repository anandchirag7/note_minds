from typing import Any, List, Optional, Dict
try:
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import (
        BaseMessage,
        HumanMessage,
        AIMessage,
        SystemMessage,
    )
    from langchain_core.outputs import ChatResult, ChatGeneration
    from langchain_core.embeddings import Embeddings
except ImportError:
    # Fallback for older versions
    from langchain.chat_models.base import BaseChatModel
    from langchain.schema import (
        BaseMessage,
        HumanMessage,
        AIMessage,
        SystemMessage,
        ChatResult,
        ChatGeneration,
    )
    from langchain.embeddings.base import Embeddings
from pydantic import Field

# Import existing LLM service
from services import llm_service

class CustomNoteMindsChat(BaseChatModel):
    """
    Wrapper around NoteMinds llm_service.chat_completion to be compatible with LangChain.
    """
    
    def _generate(
        self, messages: List[BaseMessage], stop: Optional[List[str]] = None, **kwargs: Any
    ) -> ChatResult:
        # Convert LangChain messages to NoteMinds/Ollama format dicts
        formatted_messages = []
        for msg in messages:
            role = "user"
            if isinstance(msg, HumanMessage):
                role = "user"
            elif isinstance(msg, AIMessage):
                role = "assistant"
            elif isinstance(msg, SystemMessage):
                role = "system"
            
            formatted_messages.append({"role": role, "content": msg.content})

        # Call the existing service
        # Request full response to capture tool calls or reasoning
        response_data = llm_service.chat_completion(formatted_messages, stream=False, return_full_response=True)
        
        content = ""
        if isinstance(response_data, dict):
            content = response_data.get("content", "")
            tool_calls = response_data.get("tool_calls", [])
            
            # If the model used a native tool call, convert it to ReAct format for the agent to parse
            if tool_calls:
                # Take the first tool call
                tc = tool_calls[0]
                function_name = tc.get("function", {}).get("name", "")
                arguments = tc.get("function", {}).get("arguments", {})
                
                # Assuming valid tool call
                if function_name:
                    # Extract single string argument if possible, or dump JSON
                    # Our tools generally take a single string 'query'
                    tool_input = ""
                    if isinstance(arguments, dict):
                        # Heuristic: if one key, use value. If 'query' key, use it.
                        if "query" in arguments:
                            tool_input = arguments["query"]
                        elif len(arguments) == 1:
                            tool_input = list(arguments.values())[0]
                        else:
                            import json
                            tool_input = json.dumps(arguments)
                    else:
                        tool_input = str(arguments)
                    
                    # Append Action block to content
                    # Note: We append text so the ReAct parser finds it.
                    action_block = f"\nAction: {function_name}\nAction Input: {tool_input}\n"
                    content += action_block
        else:
            # Fallback if service returned string (old behavior backup)
            content = response_data

        # Create ChatGeneration
        generation = ChatGeneration(message=AIMessage(content=content))
        
        return ChatResult(generations=[generation])

    @property
    def _llm_type(self) -> str:
        return "custom_noteminds_llm"


class CustomNoteMindsEmbeddings(Embeddings):
    """
    Wrapper around NoteMinds llm_service.get_embedding.
    """

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        # This service usually takes one text at a time in current implementation,
        # but check if we can batch. The current llm_service.get_embedding takes a single string.
        # We will loop here.
        embeddings = []
        for text in texts:
            emb = llm_service.get_embedding(text)
            embeddings.append(emb)
        return embeddings

    def embed_query(self, text: str) -> List[float]:
        return llm_service.get_embedding(text)
