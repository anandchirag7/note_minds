
import re

def extract_json_from_text(text: str):
    """
    Extracts the first JSON object or array from the text using regex.
    """
    text = text.strip()
    # Try to find JSON object {}
    match = re.search(r'\{.*\}', text, re.DOTALL)
    if match:
        return match.group(0)
    # Try to find JSON array []
    match = re.search(r'\[.*\]', text, re.DOTALL)
    if match:
        return match.group(0)
    return text
