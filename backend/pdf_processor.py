import pdfplumber
import pandas as pd
import io


def ingest_icici_bank_pdf(pdf_path: str) -> dict:
    """
    Ingest ICICI Bank PDF statement and return structured transaction JSON.
    Uses pdfplumber for table extraction as it is less dependent on external dependencies like Ghostscript.
    """
    import pdfplumber
    import re
    from datetime import datetime

    CANONICAL_COLUMNS = ["txn_date", "description", "debit", "credit", "balance"]

    COLUMN_MAP = {
        "date": "txn_date",
        "tran date": "txn_date",
        "transaction date": "txn_date",
        "value date": "txn_date",
        "narration": "description",
        "particulars": "description",
        "description": "description",
        "withdrawal": "debit",
        "debit": "debit",
        "deposit": "credit",
        "credit": "credit",
        "balance": "balance"
    }

    def normalize_col(col):
        if not col: return None
        col = str(col).lower().replace('\n', ' ').strip()
        for k, v in COLUMN_MAP.items():
            if k in col:
                return v
        return None

    def parse_amount(val):
        if val in [None, "", "nan"]:
            return None
        # Remove currency symbols, commas, 'Cr/Dr' suffixes
        clean_val = str(val).replace(",", "").replace("Cr", "").replace("Dr", "").strip()
        try:
            return float(clean_val)
        except ValueError:
            return None

    transactions = []
    
    print(f"DEBUG: Starting ingestion for {pdf_path}")

    with pdfplumber.open(pdf_path) as pdf:
        # Check if proper bank statement
        first_page_text = pdf.pages[0].extract_text() or ""
        if "icici" not in first_page_text.lower():
            print("DEBUG: 'icici' not found in first page text.") 
            # Proceeding anyway just in case, or you can raise error
        
        for page_num, page in enumerate(pdf.pages):
            tables = page. extract_tables()
            print(f"DEBUG: Page {page_num+1} - Found {len(tables)} tables")
            
            for table in tables:
                # table is list of lists
                if not table or len(table) < 2:
                    continue
                
                df = pd.DataFrame(table)
                
                width = 60
                print("-" * width)
                # Detect header row (scan first 10 rows)
                header_row_idx = None
                mapped_cols = {}
            
                for i in range(min(10, len(df))):
                    row_vals = [str(x).lower() for x in df.iloc[i] if x]
                    row_text = " ".join(row_vals)
                    
                    # DEBUG PRINT
                    print(f"DEBUG TABLE ROW {i}: {row_vals}") # Use list repr for clarity

                    # Looser match criteria
                    if ("date" in row_text) and ("narration" in row_text or "description" in row_text or "particulars" in row_text or "remarks" in row_text):
                        # Potential header
                        temp_map = {}
                        has_date = False
                        for idx, col in enumerate(df.iloc[i]):
                            norm = normalize_col(col)
                            if norm:
                                temp_map[idx] = norm
                                if norm == "txn_date": has_date = True
                        
                        # Valid if has date and description (min 2 fields for now to be safe)
                        if has_date and "description" in temp_map.values():
                            header_row_idx = i
                            mapped_cols = temp_map
                            break
                
                if header_row_idx is None:
                    continue
                    
                print(f"DEBUG: Found Header at Row {header_row_idx}: {mapped_cols}")

                # Process Data
                for i in range(header_row_idx + 1, len(df)):
                    row = df.iloc[i]
                    
                    # Skip empty/masked
                    if all(not x for x in row): continue
                    row_text = "".join([str(x) for x in row if x])
                    if "*" in row_text and "xxxx" in row_text: continue # Masked line
                    
                    record = {k: None for k in CANONICAL_COLUMNS}
                    
                    # Extract raw values
                    for col_idx, field in mapped_cols.items():
                        if col_idx < len(row):
                            record[field] = row[col_idx]
                            
                    # Cleaning
                    if not record["txn_date"]: continue
                    
                    # Date Parsing
                    date_str = str(record["txn_date"]).replace("\n", " ").strip()
                    resolved_date = None
                    # Try common formats
                    for fmt in ["%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%b-%Y"]:
                        try:
                            dt = datetime.strptime(date_str, fmt)
                            resolved_date = dt.date().isoformat()
                            break
                        except: pass
                    
                    if resolved_date:
                        record["txn_date"] = resolved_date
                    else:
                        # If date parse fails, might be a malformed line or continuation
                        continue
                        
                    # Amount Parsing
                    record["debit"] = parse_amount(record["debit"])
                    record["credit"] = parse_amount(record["credit"])
                    record["balance"] = parse_amount(record["balance"])
                    
                    # Derived Amount
                    if record["debit"] is not None and record["debit"] > 0:
                        record["amount"] = -record["debit"]
                    elif record["credit"] is not None and record["credit"] > 0:
                        record["amount"] = record["credit"]
                    else:
                        record["amount"] = 0 # or None

                    if record["description"]:
                        record["description"] = str(record["description"]).replace("\n", " ").strip()
                        transactions.append(record)

    return {
        "bank": "ICICI",
        "source_file": pdf_path,
        "transactions": transactions
    }

a = ingest_icici_bank_pdf("staement_icici.pdf")
import json
with open("icici.json", "w") as f:
    json.dump(a, f)

def extract_tables_from_pdf(file_bytes):
    """
    Extracts tables from a PDF, grouping consecutive tables with the same column count
    into single DataFrames. Returns a list of DataFrames.
    """
    tables_data = [] # List of lists of rows
    last_col_count = -1
    
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                extracted = page.extract_tables()
                
                for table in extracted:
                    # table is a list of lists of strings
                    if not table:
                        continue
                        
                    # Clean rows
                    clean_table = []
                    for row in table:
                        clean_row = [str(cell).replace('\n', ' ').strip() if cell is not None else None for cell in row]
                        # Skip empty rows
                        if any(clean_row):
                            clean_table.append(clean_row)
                    
                    if not clean_table:
                        continue
                        
                    col_count = len(clean_table[0])
                    
                    # Logic to merge or start new
                    # We merge if column count matches the CURRENT running table
                    if col_count == last_col_count and tables_data:
                        tables_data[-1].extend(clean_table)
                    else:
                        tables_data.append(clean_table)
                        last_col_count = col_count
                        
    except Exception as e:
        print(f"Error processing PDF: {e}")
        return []

    # Convert to DataFrames
    dfs = []
    for rows in tables_data:
        if not rows:
            continue
        # Normalize row lengths just in case
        max_cols = max(len(r) for r in rows)
        padded_rows = [r + [None]*(max_cols - len(r)) for r in rows]
        dfs.append(pd.DataFrame(padded_rows))
        
    return dfs

def extract_icici_tables_with_headers(pdf_bytes):
    """
    Extracts tables from an ICICI PDF and associates them with their preceding headers.
    Returns list of dicts: {'header': str, 'df': DataFrame}
    """
    import io
    extracted_data = [] 
    current_header = "Unknown Section"
    
    # Headers we are interested in (partial matching)
    TARGET_HEADERS = [
        "summary of accounts held under cust id",
        "statement of transactions in account number",
        "statement of transactions in savings account number"
    ]

    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page_num, page in enumerate(pdf.pages):
                
                # 1. Find Tables
                tables = page.find_tables() 
                
                # 2. Extract Text Lines (excluding text inside tables)
                text_lines = []
                words = page.extract_words()
                
                # Filter words that are inside any table bbox
                free_words = []
                for word in words:
                    is_inside_table = False
                    w_x0, w_top, w_x1, w_bottom = word['x0'], word['top'], word['x1'], word['bottom']
                    
                    for t in tables:
                         t_x0, t_top, t_x1, t_bottom = t.bbox
                         if (w_x0 >= t_x0 and w_x1 <= t_x1 and 
                             w_top >= t_top and w_bottom <= t_bottom):
                             is_inside_table = True
                             break
                    
                    if not is_inside_table:
                        free_words.append(word)
                
                # Reconstruct lines
                free_words.sort(key=lambda x: (x['top'], x['x0']))
                
                current_line_words = []
                current_line_top = -1
                
                for w in free_words:
                    if current_line_top == -1:
                        current_line_words.append(w)
                        current_line_top = w['top']
                    else:
                        if abs(w['top'] - current_line_top) < 5: 
                            current_line_words.append(w)
                        else:
                            line_text = " ".join([cw['text'] for cw in current_line_words])
                            avg_top = sum(cw['top'] for cw in current_line_words) / len(current_line_words)
                            text_lines.append({'text': line_text, 'top': avg_top, 'type': 'text'})
                            current_line_words = [w]
                            current_line_top = w['top']
                
                if current_line_words:
                    line_text = " ".join([cw['text'] for cw in current_line_words])
                    avg_top = sum(cw['top'] for cw in current_line_words) / len(current_line_words)
                    text_lines.append({'text': line_text, 'top': avg_top, 'type': 'text'})

                # 3. Create a combined sorted list of elements
                page_elements = []
                page_elements.extend(text_lines)
                
                for t in tables:
                    page_elements.append({'table_obj': t, 'top': t.bbox[1], 'type': 'table'})
                    
                page_elements.sort(key=lambda x: x['top'])
                
                # 4. Iterate and associate
                for elem in page_elements:
                    if elem['type'] == 'text':
                        text_lower = elem['text'].lower()
                        if any(h in text_lower for h in TARGET_HEADERS):
                            current_header = elem['text']
                            
                    elif elem['type'] == 'table':
                        t_obj = elem['table_obj']
                        data = t_obj.extract()
                        if not data: continue
                        
                        df = pd.DataFrame(data)
                        
                        # Merge with previous if header matches and cols match
                        if extracted_data and extracted_data[-1]['header'] == current_header and len(extracted_data[-1]['df'].columns) == len(df.columns):
                             # Only merge if it looks like a continuation (same cols)
                             extracted_data[-1]['df'] = pd.concat([extracted_data[-1]['df'], df], ignore_index=True)
                        else:
                            extracted_data.append({
                                "header": current_header,
                                "df": df
                            })

    except Exception as e:
        print(f"Error parsing PDF headers: {e}")
        return []

    return extracted_data
