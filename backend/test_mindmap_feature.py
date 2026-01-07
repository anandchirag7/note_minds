import asyncio
import os
import sys

import logging
from dotenv import load_dotenv

# Load env vars
load_dotenv()

# Configure Logging
logging.basicConfig(filename='test_debug.txt', level=logging.INFO, filemode='w', encoding='utf-8')

# Add backend to path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from services.universal_ingestion import UniversalIngestor

async def test():
    print("Starting Test...")
    

    # Instantiate
    # Mocking UploadFile is not needed for UniversalIngestor init per se if we don't call ingest_file
    # __init__(self, bu_id: str, doc_id: str, filename: str)
    ingestor = UniversalIngestor(bu_id="test_bu", doc_id="test_doc_123", filename="test_feature_doc.pdf")
    
    # Dummy Text
    full_text = """
    Neural Networks and Deep Learning
    
    1. Introduction
    Deep learning is a subset of machine learning based on artificial neural networks.
    Learning can be supervised, semi-supervised or unsupervised.
    
    2. Architectures
    Convolutional Neural Networks (CNNs) are used for image processing.
    Recurrent Neural Networks (RNNs) are used for natural language processing.
    Transformers are the state of the art for NLP.
    
    3. Applications
    - Computer Vision
    - Speech Recognition
    - Natural Language Processing
    """
    
    print(f"Testing with file: {ingestor.filename}")
    
    # Test 1: Export Text
    print("\n[1] Testing Text Export...")
    await ingestor._export_text_file(full_text)
    
    expected_txt = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extracted_data", "test_feature_doc.pdf.txt")
    if os.path.exists(expected_txt):
        print(f"SUCCESS: Text file created at {expected_txt}")
    else:
        print(f"FAILURE: Text file not found at {expected_txt}")

    # Test 2: MindMap JSON
    print("\n[2] Testing MindMap JSON Generation...")
    await ingestor._generate_mindmap_json(full_text)
    
    expected_json = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mindmap_json", "test_feature_doc.pdf_mindmap.json")
    if os.path.exists(expected_json):
        print(f"SUCCESS: JSON file created at {expected_json}")
        with open(expected_json, 'r') as f:
            print(f"Content preview: {f.read()[:200]}...")
    else:
        print(f"FAILURE: JSON file not found at {expected_json}")

if __name__ == "__main__":
    asyncio.run(test())
