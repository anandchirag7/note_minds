import os
import requests
import json
from dotenv import load_dotenv

load_dotenv()

INFERENCE_URL = os.getenv("INFERENCE_URL")
INFERENCE_MODEL = os.getenv("INFERENCE_MODEL")
EMBEDDING_URL = os.getenv("EMBEDDING_URL")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL")

def get_embedding(text: str):
    payload = {
        "model": EMBEDDING_MODEL,
        "prompt": text
    }
    response = requests.post(EMBEDDING_URL, json=payload)
    response.raise_for_status()
    # Ollama returns 'embedding' field
    return response.json().get("embedding")

def analyze_image(image_bytes: bytes, prompt: str = "Describe this image in detail.") -> str:
    """
    Analyzes an image using a Vision LLM (e.g., GPT-4o or similar).
    For now, this is a placeholder or can use a specific vision model if configured.
    """
    # TODO: Implement actual Vision API call here.
    # If using OpenAI with image input:
    # messages = [
    #     {"role": "user", "content": [
    #         {"type": "text", "text": prompt},
    #         {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}}
    #     ]}
    # ]
    # For now, return a generic placeholder to avoid breaking if no vision model key is set.
    return "Image description placeholder. Vision API not fully configured."

def summarize_text(text: str, max_tokens: int = 500) -> str:
    """Summarizes the given text."""
    messages = [
        {"role": "system", "content": "You are a helpful assistant. Summarize the following text concisely."},
        {"role": "user", "content": f"Text to summarize:\n{text[:4000]}"} # Truncate to avoid context window issues
    ]
    response = chat_completion(messages)
    return response if isinstance(response, str) else response.get("content", "")


def chat_completion(messages, stream=False, return_full_response=False):
    payload = {
        "model": INFERENCE_MODEL,
        "messages": messages,
        "stream": stream
    }
    response = requests.post(INFERENCE_URL, json=payload, stream=stream)
    response.raise_for_status()
    
    if not stream:
        data = response.json()
        print(f"DEBUG: Ollama Response for {messages[-1]['content'][:20]}...: {data}")
        
        message_obj = data.get("message", {})
        content = message_obj.get("content", "")
        reasoning = message_obj.get("thinking", "") # Capture reasoning if available
        tool_calls = message_obj.get("tool_calls", [])

        if not content and not tool_calls:
             print("ERROR: Ollama response content is empty or missing key.")
        
        if return_full_response:
            return {"content": content, "reasoning": reasoning, "tool_calls": tool_calls}

        return content
    
    return response

def extract_entities(text: str):
    prompt = f"""
    Extract key concepts, products, and organizations from the following text.
    Return ONLY a JSON list of strings. No markdown.
    
    Text: {text[:2000]}
    """
    messages = [{"role": "user", "content": prompt}]
    result = chat_completion(messages)
    try:
        # Simple JSON extraction
        json_str = result.strip()
        if "```json" in json_str:
            json_str = json_str.split("```json")[1].split("```")[0].strip()
        elif "```" in json_str:
            json_str = json_str.split("```")[1].split("```")[0].strip()
        return json.loads(json_str)
    except:
        return []

def summarize_community(texts: list):
    combined_text = "\n---\n".join(texts)[:5000]
    prompt = f"""
    Summarize the following collection of related document chunks into a single, cohesive theme.
    Keep it under 30 words.
    
    Texts:
    {combined_text}
    """
    messages = [{"role": "user", "content": prompt}]
    return chat_completion(messages)
