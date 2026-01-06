import fitz  # PyMuPDF
import pandas as pd
import docx
import io
from pptx import Presentation

def extract_pdf_content(file_bytes):
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    text = ""
    for page in doc:
        text += page.get_text() + "\n\n"
    return text

def extract_docx_content(file_bytes):
    doc = docx.Document(io.BytesIO(file_bytes))
    return "\n".join([para.text for para in doc.paragraphs])

def extract_pptx_content(file_bytes):
    prs = Presentation(io.BytesIO(file_bytes))
    text = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if hasattr(shape, "text"):
                text.append(shape.text)
    return "\n".join(text)

def extract_csv_excel_content(file_bytes, filename):
    if filename.endswith('.csv'):
        df = pd.read_csv(io.BytesIO(file_bytes))
    else:
        df = pd.read_excel(io.BytesIO(file_bytes))
    
    # Narrative transformation
    rows = []
    for idx, row in df.iterrows():
        narrative = f"Row {idx + 1}: " + ", ".join([f"{col} is {val}" for col, val in row.items()])
        rows.append(narrative)
    
    return "\n".join(rows)

def split_text(text, chunk_size=1000, overlap=100):
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end])
        start += (chunk_size - overlap)
    return chunks
