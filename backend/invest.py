import streamlit as st
import pandas as pd
import sqlite3
import requests
import json
import hashlib
import tempfile
import os
from pdf_processor import extract_icici_tables_with_headers
from icici_extractor import ingest_icici_pdf_to_json

# =====================================================
# CONFIG
# =====================================================
DB_PATH = "finance_user.db"
INFERENCE_URL = "http://localhost:11434/api/chat"
MODEL = "gpt-oss:120b-cloud"

INDIAN_BANKS = {
    "Public Sector Banks": [
        "State Bank of India", "Punjab National Bank", "Bank of Baroda",
        "Canara Bank", "Union Bank of India", "Bank of India", "Indian Bank",
        "Central Bank of India", "Indian Overseas Bank", "UCO Bank",
        "Bank of Maharashtra", "Punjab & Sind Bank"
    ],
    "Private Sector Banks": [
        "HDFC Bank", "ICICI Bank", "Axis Bank", "Kotak Mahindra Bank",
        "IndusInd Bank", "Yes Bank", "IDFC First Bank", "Federal Bank",
        "Bandhan Bank", "South Indian Bank", "RBL Bank", "Karur Vysya Bank",
        "City Union Bank", "Tamilnad Mercantile Bank", "DCB Bank",
        "Jammu & Kashmir Bank", "Karnataka Bank", "Nainital Bank", "CSB Bank"
    ],
    "Small Finance Banks": [
        "AU Small Finance Bank", "Equitas Small Finance Bank", "Ujjivan Small Finance Bank",
        "Suryoday Small Finance Bank", "ESAF Small Finance Bank", "Jana Small Finance Bank",
        "North East Small Finance Bank", "Capital Small Finance Bank", 
        "Fincare Small Finance Bank", "Utkarsh Small Finance Bank", 
        "Shivalik Small Finance Bank"
    ],
    "Payments Banks": [
        "Airtel Payments Bank", "India Post Payments Bank", "Paytm Payments Bank",
        "Fino Payments Bank", "Jio Payments Bank"
    ],
    "Foreign Banks in India": [
        "Citibank", "HSBC", "Standard Chartered Bank", "Deutsche Bank",
        "Barclays Bank", "BNP Paribas", "DBS Bank", "Bank of America",
        "JP Morgan Chase Bank", "MUFG Bank", "Mizuho Bank",
        "Credit Suisse", "UBS", "Societe Generale", "Doha Bank", 
        "Qatar National Bank"
    ],
    "Regional Rural Banks": [
        "Andhra Pradesh Grameena Vikas Bank", "Aryavart Bank", "Baroda Gujarat Gramin Bank",
        "Bangiya Gramin Vikash Bank", "Kerala Gramin Bank", "Karnataka Gramin Bank", 
        "Madhya Pradesh Gramin Bank", "Rajasthan Marudhara Gramin Bank", 
        "Saptagiri Grameena Bank", "Utkal Grameen Bank"
    ],
    "Cooperative Banks (Major)": [
        "Saraswat Cooperative Bank", "Cosmos Cooperative Bank", "Abhyudaya Cooperative Bank", 
        "Janata Sahakari Bank", "Punjab & Maharashtra Cooperative Bank", 
        "TJSB Sahakari Bank", "Kalupur Commercial Cooperative Bank"
    ]
}

# =====================================================
# DATABASE INIT
# =====================================================
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    # 1. Categories Table (Mirrors Supabase)
    c.execute("""
    CREATE TABLE IF NOT EXISTS categories (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        type TEXT CHECK (type IN ('income', 'expense')),
        group_name TEXT,
        is_subcategory BOOLEAN DEFAULT 0,
        parent_category_id TEXT,
        description TEXT,
        is_hidden BOOLEAN DEFAULT 0
    )
    """)

    # 2. Uploaded Files Tracking
    c.execute("""
    CREATE TABLE IF NOT EXISTS uploaded_files (
        file_hash TEXT,
        user_id TEXT,
        filename TEXT,
        upload_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (file_hash, user_id)
    )
    """)

    # 3. Payee Master (User Scoped)
    c.execute("""
    CREATE TABLE IF NOT EXISTS payee_master (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT,
        payee_name TEXT,
        category TEXT,
        txn_type TEXT,
        UNIQUE(user_id, payee_name)
    )
    """)

    # 4. Staging Transactions (User Scoped)
    c.execute("""
    CREATE TABLE IF NOT EXISTS staging_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT,
        txn_date TEXT,
        description TEXT,
        amount REAL,
        debit REAL,
        credit REAL,
        balance REAL,
        inferred_payee TEXT,
        inferred_category TEXT,
        inferred_type TEXT,
        inferred_payee_clean TEXT,
        resolved_payee TEXT,
        resolved_category TEXT,
        resolved_type TEXT,
        final_category TEXT,
        final_type TEXT,
        updated_payee TEXT,
        row_hash TEXT,
        status TEXT DEFAULT 'PENDING'
    )
    """)

    # Migration: Ensure row_hash exists in staging_transactions
    try:
        c.execute("SELECT row_hash FROM staging_transactions LIMIT 1")
    except sqlite3.OperationalError:
        c.execute("ALTER TABLE staging_transactions ADD COLUMN row_hash TEXT")
    
    # 5. Schema Registry (Global or User? Let's make it Global for efficiency, headers are universal)
    c.execute("""
    CREATE TABLE IF NOT EXISTS schema_registry (
        file_hash TEXT PRIMARY KEY,
        mapping_json TEXT
    )
    """)

    # 6. Main Transactions (User Scoped)
    c.execute("""
    CREATE TABLE IF NOT EXISTS main_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT,
        txn_date TEXT,
        description TEXT,
        amount REAL,
        debit REAL,
        credit REAL,
        balance REAL,
        payee TEXT,
        category TEXT,
        type TEXT,
        row_hash TEXT,
        file_hash TEXT,
        ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, row_hash)
    )
    """)

    # Migration: Ensure file_hash exists in main_transactions
    try:
        c.execute("SELECT file_hash FROM main_transactions LIMIT 1")
    except sqlite3.OperationalError:
        c.execute("ALTER TABLE main_transactions ADD COLUMN file_hash TEXT")

    # 7. Cache (Global LLM Cache)
    c.execute("""
    CREATE TABLE IF NOT EXISTS description_cache (
        description_hash TEXT PRIMARY KEY,
        json_response TEXT
    )
    """)

    conn.commit()
    conn.close()

# =====================================================
# UTILS
# =====================================================
def hash_file(file_bytes):
    return hashlib.md5(file_bytes).hexdigest()

def auto_fix_mapping(mapping, df):
    st.write("im in the mapping fix")
    if not isinstance(mapping, dict):
        return mapping

    if all(v is None for v in mapping.values()):
        cols = [c.lower() for c in df.columns]

        def find(keywords):
            for c in df.columns:
                if any(k in c.lower() for k in keywords):
                    return c
            return None
        st.write(find)
        return {
            "txn_date": find(["date"]),
            "description": find(["desc", "narration", "particular"]),
            "debit": find(["debit", "withdraw"]),
            "credit": find(["credit", "deposit"]),
            "amount": find(["amount"]),
            "balance": find(["balance"])
        }

    return mapping


def remove_masked_rows(df):
    def is_masked(row):
        text = " ".join(row.astype(str))
        star_ratio = text.count("*") / max(len(text), 1)
        return star_ratio > 0.4  # >40% masked

    df = df[~df.apply(is_masked, axis=1)]
    df = df.reset_index(drop=True)
    return df

def call_llm(prompt):
    payload = {
        "model": MODEL,
        "stream": False,
        "messages": [
            {"role": "system", "content": "You are a precise financial data classifier."},
            {"role": "user", "content": prompt}
        ]
    }
    r = requests.post(INFERENCE_URL, json=payload)
    r.raise_for_status()
    return r.json()["message"]["content"]

# =====================================================
# TABLE BOUNDARY DETECTION (CRITICAL FIX)
# =====================================================
def detect_header_row(df):
    keywords = [
        "date", "txn", "transaction", "narration",
        "description", "amount", "debit", "credit", "balance"
    ]

    for i in range(min(40, len(df))):
        row_text = " ".join(df.iloc[i].astype(str).str.lower())
        hits = sum(k in row_text for k in keywords)
        if hits >= 2:
            return i
    return None

def extract_transaction_table(raw_df):
    header_row = detect_header_row(raw_df)
    if header_row is None:
        raise ValueError("Could not detect transaction table header")

    df = raw_df.copy()
    df.columns = df.iloc[header_row]
    df = df.iloc[header_row + 1:]

    df = df.dropna(how="all")

    # Remove footer metadata
    footer_keywords = ["total", "summary", "closing balance", "note", "disclaimer"]
    df = df[
        ~df.apply(
            lambda r: r.astype(str)
            .str.lower()
            .str.contains("|".join(footer_keywords))
            .any(),
            axis=1
        )
    ]

    df = df.reset_index(drop=True)
    
    # Remove repeated headers (common in multi-page PDFs)
    # Filter rows that look like the current columns
    current_cols = [str(c).lower().strip() for c in df.columns]
    
    def is_header_row(row):
        # Check if row values strongly resemble the column names
        row_vals = [str(r).lower().strip() for r in row if pd.notna(r)]
        matches = sum(1 for v in row_vals if v in current_cols)
        # If more than 50% match, it's likely a repeated header
        return matches > (len(current_cols) * 0.5)

    df = df[~df.apply(is_header_row, axis=1)]
    df = df.reset_index(drop=True)
    
    return df

# =====================================================
# HEADER CLEANING
# =====================================================
def clean_headers(df):
    df.columns = (
        df.columns.astype(str)
        .str.strip()
        .str.replace("\n", " ")
        .str.replace("  ", " ")
    )
    return df

# =====================================================
# DYNAMIC LLM COLUMN MAPPING
# =====================================================
def infer_column_mapping(df):
    sample = df.head(5).to_dict(orient="records")

    prompt = f"""
You are performing SCHEMA MAPPING.

IMPORTANT:
- DO NOT extract transaction values
- DO NOT return dates, numbers, or descriptions
- ONLY return COLUMN NAMES from the provided headers

Task:
Map the provided column headers to canonical transaction fields.

Canonical fields:
- txn_date
- description
- debit
- credit
- amount
- balance

Rules:
- Return column NAMES exactly as they appear in headers
- NEVER return actual data values
- Prefer debit/credit over amount if both exist
- Use null if a column truly does not exist
- txn_date and description MUST be mapped

Column headers (authoritative):
{list(df.columns)}

Sample rows (context only, NOT for extraction):
{sample}

Return STRICT JSON ONLY in this format:
{{
  "txn_date": "COLUMN_NAME",
  "description": "COLUMN_NAME",
  "debit": "COLUMN_NAME or null",
  "credit": "COLUMN_NAME or null",
  "amount": "COLUMN_NAME or null",
  "balance": "COLUMN_NAME or null"
}}
"""
    try:
        res = json.loads(call_llm(prompt))
        if isinstance(res, list):
            res = res[0] if res else {}
        return res
    except Exception as e:
        st.error(f"Failed to parse LLM schema mapping: {e}")
        return {}

# =====================================================
# APPLY MAPPING SAFELY
# =====================================================
def apply_mapping(df, mapping):
    normalized = pd.DataFrame()

    for target, source in mapping.items():
        if source and source in df.columns:
            normalized[target] = df[source]
        else:
            normalized[target] = pd.Series([None] * len(df))

    normalized = normalized.dropna(subset=["description"], how="all")

    if normalized["amount"].notnull().any():
        normalized["amount"] = pd.to_numeric(normalized["amount"], errors="coerce")
        normalized["debit"] = normalized["amount"].apply(
            lambda x: abs(x) if pd.notna(x) and x < 0 else None
        )
        normalized["credit"] = normalized["amount"].apply(
            lambda x: x if pd.notna(x) and x > 0 else None
        )

    return normalized

def validate_mapping(mapping, df):
    for k, v in mapping.items():
        if v is not None and v not in df.columns:
            raise ValueError(
                f"Invalid mapping: '{v}' is not a column name for '{k}'"
            )
    return mapping


# =====================================================
# PAYEE INFERENCE
# =====================================================
def infer_payee(description):
    prompt = f"""
Extract:
1. Payee
2. Category
3. Type (Income or Expense)

Transaction description:
{description}

Return STRICT JSON:
{{"payee":"","category":"","type":""}}
"""
    try:
        return json.loads(call_llm(prompt))
    except:
        return {"payee": "Unknown", "category": "Uncategorized", "type": "Expense"}

def compute_row_hash(row):
    # Create a unique string from key columns to identify duplicates
    raw = f"{row.get('txn_date')}{row.get('description')}{row.get('amount')}{row.get('balance')}"
    return hashlib.md5(raw.encode()).hexdigest()

def init_session_state():
    if "user_id" not in st.session_state:
        st.session_state.user_id = None
    if "wizard_step" not in st.session_state:
        st.session_state.wizard_step = 1
    if "staged_df" not in st.session_state:
        st.session_state.staged_df = None
    if "deduped_df" not in st.session_state:
        st.session_state.deduped_df = None
    if "view_mode" not in st.session_state:
        st.session_state.view_mode = "wizard"
    if "chat_messages" not in st.session_state:
        st.session_state.chat_messages = []

def login_screen():
    st.markdown("## 🔐 Login to Note Minds Finance")
    username = st.text_input("Enter your username to access your data:")
    if st.button("Login"):
        if username.strip():
            st.session_state.user_id = username.strip().lower() # Case insensitive ID
            st.rerun()
        else:
            st.warning("Please enter a valid username.")

def chat_interface():
    st.header("💬 Chat with your Financial Data")
    
    # Display History
    for msg in st.session_state.chat_messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if "data" in msg:
                st.dataframe(msg["data"])

    if prompt := st.chat_input("Ask a question (e.g., 'Total spent on Food this month?')"):
        # User Message
        st.session_state.chat_messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        # Assistant Logic
        with st.chat_message("assistant"):
            with st.spinner("Thinking..."):
                user_id = st.session_state.user_id
                
                # 1. Generate SQL
                system_prompt = f"""
                You are a SQLite expert. Convert the question to a SQL query for table `main_transactions`.
                
                Constraints:
                1. Schema: main_transactions(txn_date, description, debit (expense - money spent), credit (income - money received), category, payee, type, file_hash, user_id)
                2. IMPORTANT: You MUST filter by `user_id = '{user_id}'` in the WHERE clause.
                3. Return ONLY the SQL query. No markdown, no explanations.
                4. Use `txn_date` for time filters (Format YYYY-MM-DD).
                5. Search Preference: When filtering by name/entity (e.g., "Starbucks"), search the `payee` column. Do NOT search `description` unless the user explicitly asks for "description" or "memo".
                6. Text matching MUST be case-insensitive (use `LIKE` or `LOWER()`).
                
                Question: {prompt}
                """
                
                sql_query = call_llm(system_prompt).strip().replace("```sql", "").replace("```", "")
                
                # Safety Check
                if "user_id" not in sql_query:
                     # Force injection if missing
                     if "WHERE" in sql_query.upper():
                         sql_query = sql_query.replace("WHERE", f"WHERE user_id='{user_id}' AND")
                     else:
                         sql_query += f" WHERE user_id='{user_id}'"
                
                st.markdown(f"```sql\n{sql_query}\n```")
                
                conn = sqlite3.connect(DB_PATH)
                try:
                    df = pd.read_sql(sql_query, conn)
                    msg_content = f"Found {len(df)} results."
                    st.dataframe(df)
                    st.session_state.chat_messages.append({"role": "assistant", "content": msg_content, "data": df})
                except Exception as e:
                    err_msg = f"SQL Error: {e}"
                    st.error(err_msg)
                    st.session_state.chat_messages.append({"role": "assistant", "content": err_msg})
                finally:
                    conn.close()

# =====================================================
# STREAMLIT APP: WIZARD FLOW
# =====================================================
st.set_page_config(layout="wide")
st.title("🏦 Transaction Import Wizard")

init_db()
init_session_state()

if not st.session_state.user_id:
    login_screen()
    st.stop()

# Sidebar: User Info & Actions
with st.sidebar:
    st.write(f"Logged in as: **{st.session_state.user_id}**")
    
    st.divider()
    
    # Navigation
    if st.session_state.view_mode == "wizard":
        if st.button("💬 Interact with Data"):
            st.session_state.view_mode = "chat"
            st.rerun()
    else:
        if st.button("⬅️ Back to Wizard"):
            st.session_state.view_mode = "wizard"
            st.rerun()
            
    st.divider()
    
    if st.button("Logout"):
        st.session_state.user_id = None
        st.session_state.wizard_step = 1
        st.session_state.staged_df = None
        st.session_state.view_mode = "wizard" # Reset view
        st.session_state.chat_messages = []
        st.rerun()

# -----------------------------------------------------
# VIEW CONTROLLER
# -----------------------------------------------------
if st.session_state.view_mode == "chat":
    chat_interface()
    st.stop() # Stop execution so Wizard doesn't render

# Wizard Logic Continues Below...
# Progress Bar
if st.session_state.view_mode == "wizard":
    steps = ["Upload & Dedupe", "Review Payees", "Review Categories", "Final Commit"]
    current_progress = (st.session_state.wizard_step / 4)
    st.progress(current_progress)
    st.caption(f"Step {st.session_state.wizard_step} of 4: {steps[st.session_state.wizard_step-1]}")

# -----------------------------------------------------
# STEP 1: UPLOAD & DEDUPLICATE
# -----------------------------------------------------
if st.session_state.wizard_step == 1:
    # st.header("Step 1: Upload & Deduplicate")
    
    st.header("Step 1: Upload & Deduplicate")
    
    # Flatten bank list for dropdown
    all_banks = []
    for category, banks in INDIAN_BANKS.items():
        all_banks.extend(sorted(banks))
    all_banks = sorted(all_banks)
    
    selected_bank = st.selectbox("Select Your Bank", ["Select a Bank"] + all_banks)
    
    if selected_bank != "Select a Bank":
        uploaded = st.file_uploader(f"Upload {selected_bank} Statement (CSV, Excel, PDF)", type=["csv", "xlsx", "pdf"])
    else:
        uploaded = None

    if uploaded:
        file_bytes = uploaded.getvalue()
        file_id = hash_file(file_bytes)
        st.session_state.current_file_hash = file_id
        user_id = st.session_state.user_id
        
        # Use session state to persist "Overwrite/New" decision
        file_key = f"proc_{file_id}_{user_id}"
        process_file = st.session_state.get(file_key, False)

        if not process_file:
            # Check for existing upload
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute("SELECT filename, upload_date FROM uploaded_files WHERE file_hash=? AND user_id=?", (file_id, user_id))
            existing_file = c.fetchone()
            
            if existing_file:
                st.warning(f"⚠️ File '{existing_file[0]}' was uploaded on {existing_file[1]}.")
                st.write("Do you want to **DROP** all previous data from this file and reload it?")
                
                if st.button("🗑️ Drop Previous & Reload"):
                    # DELETE previous data
                    c.execute("DELETE FROM main_transactions WHERE user_id=? AND file_hash=?", (user_id, file_id))
                    c.execute("DELETE FROM uploaded_files WHERE user_id=? AND file_hash=?", (user_id, file_id))
                    conn.commit()
                    
                    st.toast("Previous data dropped! Reloading...")
                    st.session_state[file_key] = True
                    conn.close()
                    st.rerun()
                
                st.info("If you only want to add *new* records from this file (handle overlaps), just rename the file and upload.")
                conn.close()
                st.stop() # Stop here if waiting for decision
                
                
            else:
                conn.close()
                # New file, auto-approve processing
                st.session_state[file_key] = True
                st.rerun()
            
        if process_file:
            # Re-establish connection for processing
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            
            is_pre_processed = False # Flag for specialized parsers
            
            if uploaded.name.endswith(".csv"):
                raw_df = pd.read_csv(uploaded, header=None)
            elif uploaded.name.endswith(".xlsx"):
                raw_df = pd.read_excel(uploaded, header=None)
            elif uploaded.name.lower().endswith(".pdf"):
                
                # Check mode based on bank selection
                if selected_bank == "ICICI Bank":
                    st.info("Using Specialized ICICI Bank Parser...")
                    with st.spinner("Processing ICICI Statement..."):
                        # Save to temp file because extractor expects path
                        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                            tmp.write(uploaded.getvalue())
                            tmp_path = tmp.name
                        
                        try:
                            result = ingest_icici_pdf_to_json(tmp_path)
                            txns = result.get("transactions", [])
                            if not txns:
                                st.error("No transactions found in ICICI statement.")
                                st.stop()
                                
                            raw_df = pd.DataFrame(txns)
                            is_pre_processed = True # Mark as clean
                            st.success(f"Extracted {len(raw_df)} transactions.")
                        except Exception as e:
                            st.error(f"ICICI Extraction Error: {e}")
                            st.button("Retry") # Allow retry
                            st.stop()
                        finally:
                            if os.path.exists(tmp_path):
                                os.remove(tmp_path)
                                
                else:
                    st.info(f"Using Generic Table Scanner for {selected_bank}...")
                    # Cache PDF extraction
                    tables_key = f"pdf_tables_v3_{file_id}" # Update key version
                    if tables_key not in st.session_state:
                        with st.spinner("Scanning PDF for tables and headers..."):
                            # Returns list of {'header': str, 'df': DataFrame}
                            st.session_state[tables_key] = extract_icici_tables_with_headers(uploaded.getvalue())
                    
                    extracted_data = st.session_state[tables_key]
                    
                    if not extracted_data:
                        st.error("No tables found in this PDF! Try converting to Excel.")
                        st.stop()
                        
                    st.info(f"📄 Found {len(extracted_data)} section(s) in the PDF. Please select the one containing your transactions:")
                    
                    def format_option(idx):
                        item = extracted_data[idx]
                        header = item['header']
                        rows = len(item['df'])
                        cols = len(item['df'].columns)
                        return f"{header} ({rows} rows, {cols} cols)"
                        
                    selected_idx = st.selectbox("Select Table Section", options=range(len(extracted_data)), format_func=format_option)
                    
                    raw_df = extracted_data[selected_idx]['df']
                    st.write(f"### Preview: {extracted_data[selected_idx]['header']}")
                    st.dataframe(raw_df.head(3))
                
            else:
                st.error("Unsupported file format")
                st.stop()
            
            # 1. Extract & Clean
            if not is_pre_processed:
                df = extract_transaction_table(raw_df)
                df = clean_headers(df)
                df = remove_masked_rows(df)
            else:
                df = raw_df # Already clean

            st.info(f"Raw rows detected: {len(df)}")

            # 2. Schema Mapping
            if not is_pre_processed:
                c.execute("SELECT mapping_json FROM schema_registry WHERE file_hash=?", (file_id,))
                row = c.fetchone()
                
                if row:
                    mapping = json.loads(row[0])
                    st.success("Used existing schema mapping for this file.")
                else:
                    with st.spinner("Inferring column mapping..."):
                        mapping = infer_column_mapping(df)
                        mapping = auto_fix_mapping(mapping, df)
                        mapping = validate_mapping(mapping, df)
                        c.execute("INSERT OR REPLACE INTO schema_registry VALUES (?, ?)", (file_id, json.dumps(mapping)))
                        st.success("Inferred new schema mapping.")
            else:
                 # Create identity mapping for pre-processed data
                 # The extractor returns canonical columns: txn_date, description, debit, credit, balance, amount
                 mapping = {
                     "txn_date": "txn_date",
                     "description": "description",
                     "debit": "debit",
                     "credit": "credit",
                     "amount": "amount", # or calculate from debit/credit if needed, but apply_mapping handles it
                     "balance": "balance"
                 }
            
            normalized = apply_mapping(df, mapping)
            
            # --- DATE VALIDATION ---
            # Enforce strict date format. Drop invalid rows.
            initial_count = len(normalized)
            # Fix: Use dayfirst=True to handle DD/MM/YY vs MM/DD/YY ambiguity
            normalized["txn_date"] = pd.to_datetime(normalized["txn_date"], dayfirst=True, errors="coerce")
            
            # Drop invalid dates
            normalized = normalized.dropna(subset=["txn_date"])
            dropped_count = initial_count - len(normalized)
            
            if dropped_count > 0:
                st.warning(f"⚠️ Dropped {dropped_count} rows with invalid dates. Only valid date entries are processed.")
            
            if normalized.empty:
                st.error("No valid transactions found after date validation!")
                conn.close()
                st.stop()

            # Format to string YYYY-MM-DD for consistency
            normalized["txn_date"] = normalized["txn_date"].dt.strftime("%Y-%m-%d")
            # -----------------------

            # 3. Hash & Deduplicate (User Scoped)
            normalized["row_hash"] = normalized.apply(compute_row_hash, axis=1)
            
            existing_hashes = pd.read_sql(
                "SELECT row_hash FROM main_transactions WHERE user_id=?", 
                conn, 
                params=(user_id,)
            )["row_hash"].tolist()
            
            # Filter duplicates
            new_transactions = normalized[~normalized["row_hash"].isin(existing_hashes)].copy()
            duplicates_count = len(normalized) - len(new_transactions)
            
            # 4. Truncate Staging & Save Upload Record
            c.execute("DELETE FROM staging_transactions WHERE user_id=?", (user_id,))
            c.execute("INSERT OR REPLACE INTO uploaded_files (file_hash, user_id, filename) VALUES (?, ?, ?)", 
                      (file_id, user_id, uploaded.name))
            conn.commit()
            
            if duplicates_count > 0:
                st.warning(f"Skipped {duplicates_count} duplicate transactions already in database.")
            
            if new_transactions.empty:
                st.error("All transactions in this file are already imported!")
                
                st.write("Do you want to **DROP** the specific transactions that match this file and re-import them?")
                if st.button("♻️ Force Drop Duplicates & Import"):
                    # Delete transactions matching the ROW HASHES of this file
                    # This handles legacy data where file_hash might be missing
                    hashes_to_drop = normalized["row_hash"].tolist()
                    
                    # Chunk deletions if too many? SQLite handles large IN lists okay mostly, but let's be safe-ish?
                    # For <1000 rows it's fine.
                    c.execute(f"DELETE FROM main_transactions WHERE user_id=? AND row_hash IN ({','.join(['?']*len(hashes_to_drop))})", 
                              (user_id, *hashes_to_drop))
                    
                    # Also clean up uploaded_files to be clean
                    c.execute("DELETE FROM uploaded_files WHERE user_id=? AND file_hash=?", (user_id, file_id))
                    
                    conn.commit()
                    conn.close()
                    st.toast("Duplicates dropped! Re-processing...")
                    st.rerun()
                
                conn.close()
                st.stop()
            
            # 5. Persist to Staging DB
            new_transactions["user_id"] = user_id
            new_transactions["status"] = "PENDING"
            # Ensure columns match DB schema
            # We need to map 'new_transactions' cols to 'staging_transactions' cols
            # normalized has: txn_date, description, amount, debit, credit, balance, row_hash
            # staging has: id, user_id, txn_date, description, amount... inferred_payee...
            
            # We'll rely on session state for the Wizard logic, but saving to DB for record
            # Actually, to follow "truncate and load", we should save.
            # Let's save the core fields.
            new_transactions.to_sql("staging_transactions", conn, if_exists="append", index=False, dtype={"user_id": "TEXT"})
            conn.commit()
            conn.close()
            
            st.success(f"Ready to import {len(new_transactions)} NEW transactions.")
            st.dataframe(new_transactions.head())

            if st.button("Start Review (Next Step)"):
                st.session_state.staged_df = new_transactions
                st.session_state.wizard_step = 2
                st.rerun()
        else:
            conn.close()

# -----------------------------------------------------
# STEP 2: REVIEW PAYEES
# -----------------------------------------------------
elif st.session_state.wizard_step == 2:
    st.header("Step 2: Map Payees")
    
    df = st.session_state.staged_df
    
    # 1. Inference (Optimized with Cache & Parallel)
    if "inferred_payee" not in df.columns:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        
        unique_desc = df["description"].astype(str).unique()
        desc_map = {}
        missing_descs = []
        
        # Check Cache
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        
        for d in unique_desc:
            d_hash = hashlib.md5(d.encode()).hexdigest()
            c.execute("SELECT json_response FROM description_cache WHERE description_hash=?", (d_hash,))
            row = c.fetchone()
            if row:
                desc_map[str(d)] = json.loads(row[0])
            else:
                missing_descs.append(d)
        conn.close()
        
        # Run Inference for Missing
        if missing_descs:
            st.info(f"Inferring {len(missing_descs)} new payees (Cached: {len(unique_desc) - len(missing_descs)})...")
            
            progress_bar = st.progress(0)
            completed_count = 0
            
            with ThreadPoolExecutor(max_workers=10) as executor:
                future_to_desc = {executor.submit(infer_payee, d): d for d in missing_descs}
                
                # We need a fresh connection for writing to cache to avoid thread issues or locking
                # Actually best to write batch at end, or use queue.
                # Simplest: collecting results then batch insert.
                
                new_results = []
                
                for future in as_completed(future_to_desc):
                    d = future_to_desc[future]
                    try:
                        res = future.result()
                        desc_map[str(d)] = res
                        
                        d_hash = hashlib.md5(d.encode()).hexdigest()
                        new_results.append((d_hash, json.dumps(res)))
                    except Exception as e:
                        st.error(f"Error inferring {d}: {e}")
                    
                    completed_count += 1
                    progress_bar.progress(completed_count / len(missing_descs))
            
            # Batch Insert into Cache
            if new_results:
                conn = sqlite3.connect(DB_PATH)
                c = conn.cursor()
                c.executemany("INSERT OR REPLACE INTO description_cache VALUES (?, ?)", new_results)
                conn.commit()
                conn.close()
        
        # Apply to DF
        st.session_state.staged_df["inferred_payee"] = df["description"].map(lambda x: desc_map.get(str(x), {}).get("payee", "Unknown"))
        st.session_state.staged_df["inferred_category"] = df["description"].map(lambda x: desc_map.get(str(x), {}).get("category", "Uncategorized"))
        st.session_state.staged_df["inferred_type"] = df["description"].map(lambda x: desc_map.get(str(x), {}).get("type", "Expense"))
        
        # Normalize Payee Names (Fix Duplicates)
        st.session_state.staged_df["inferred_payee_clean"] = st.session_state.staged_df["inferred_payee"].astype(str).str.strip().str.title()

    # 2. Prepare Editor Data
    # Get unique payees based on CLEAN name
    unique_payees = st.session_state.staged_df.groupby("inferred_payee_clean")[[
        "inferred_payee", "inferred_category", "inferred_type"
    ]].first().reset_index()
    
    conn = sqlite3.connect(DB_PATH)
    user_id = st.session_state.user_id
    existing_payees = pd.read_sql(
        "SELECT payee_name FROM payee_master WHERE user_id=?", 
        conn, 
        params=(user_id,)
    )["payee_name"].tolist()
    conn.close()

    st.info(f"Unique Payees to Review: {len(unique_payees)}")
    
    # -----------------------------------------------------
    # AI AUTO-GROUPING
    # -----------------------------------------------------
    if st.button("🤖 Auto-Group Similar Payees"):
        payee_list = unique_payees["inferred_payee_clean"].tolist()
        if len(payee_list) > 200:
            st.warning("Too many payees for auto-grouping (limit 200). Processing top 200.")
            payee_list = payee_list[:200]
            
        with st.spinner("Asking AI to group similar payees..."):
            prompt = f"""
            You are a data cleaning assistant. Group similar payee names into a single canonical name.
            
            Input Payees:
            {payee_list}
            
            Instructions:
            1. Identify variants (e.g., "Starbucks Coffee", "Starbucks #123" -> "Starbucks").
            2. Return a JSON object where Key = Original Input Name, Value = Canonical Name.
            3. If a name is already unique/clean, map it to itself or omit it.
            4. Be aggressive in grouping clear duplicates.
            
            Return STRICT JSON:
            {{"Original Name": "Canonical Name"}}
            """
            try:
                # We reuse the global call_llm but might need chunking for very large lists
                # For now assume reasonable size
                res = call_llm(prompt)
                group_map = json.loads(res)
                
                # Sanitize: ensure keys exist in our list
                # User requested ALL values to be populated, even if unchanged
                valid_group_map = {k: v for k, v in group_map.items() if k in payee_list}
                
                if valid_group_map:
                    st.session_state.auto_grouped_map = valid_group_map
                    st.toast(f"AI suggested {len(valid_group_map)} groupings!")
                    st.rerun()
                else:
                    st.info("AI didn't find any new groupings needed.")
            except Exception as e:
                st.error(f"AI Grouping failed: {e}")

    # Editor Prep
    editor_df = unique_payees.copy()
    editor_df["updated_payee"] = None
    
    # Apply AI Suggestions to Manual Payee
    group_suggestions = st.session_state.get("auto_grouped_map", {})
    editor_df["manual_payee"] = editor_df["inferred_payee_clean"].map(group_suggestions)
    
    # Preference Logic Part 1: Populate Rename with Normalized if empty
    editor_df["manual_payee"] = editor_df["manual_payee"].fillna(editor_df["inferred_payee_clean"])
    
    editor_df = editor_df[[
        "inferred_payee_clean", "updated_payee", "manual_payee", 
        "inferred_category", "inferred_type"
    ]]

    edited_payees = st.data_editor(
        editor_df,
        column_config={
            "inferred_payee_clean": st.column_config.TextColumn("Payee (Normalized)", disabled=True),
            "updated_payee": st.column_config.SelectboxColumn("Map to Existing", options=existing_payees),
            "manual_payee": st.column_config.TextColumn("Rename (New)"),
            "inferred_category": st.column_config.TextColumn("Category"),
            "inferred_type": st.column_config.SelectboxColumn("Type", options=["Expense", "Income"])
        },
        use_container_width=True,
        hide_index=True,
        key="step2_editor"
    )

    if st.button("Confirm Payees & Next"):
        # Process the edits
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        
        # Create a mapping dictionary: inferred_payee_clean -> final_props
        payee_map = {}
        
        for index, row in edited_payees.iterrows():
            clean_name = row["inferred_payee_clean"]
            manual = row["manual_payee"]
            existing = row["updated_payee"]
            
            # Preference Logic Part 2: Existing > Rename > Normalized
            if existing:
                final_name = existing
            elif manual and str(manual).strip():
                final_name = str(manual).strip()
            else:
                final_name = clean_name
            
            payee_map[clean_name] = {
                "payee": final_name,
                "category": row["inferred_category"],
                "type": row["inferred_type"]
            }
            
            # Upsert into payee_master (User Scoped)
            c.execute("""
            INSERT OR IGNORE INTO payee_master (user_id, payee_name, category, txn_type)
            VALUES (?, ?, ?, ?)
            """, (user_id, final_name, row["inferred_category"], row["inferred_type"]))
            
        conn.commit()
        conn.close()
        
        # Apply to Staging DF using CLEAN name
        st.session_state.staged_df["resolved_payee"] = st.session_state.staged_df["inferred_payee_clean"].map(
            lambda x: payee_map.get(x, {}).get("payee", x)
        )
        st.session_state.staged_df["resolved_category"] = st.session_state.staged_df["inferred_payee_clean"].map(
            lambda x: payee_map.get(x, {}).get("category")
        )
        st.session_state.staged_df["resolved_type"] = st.session_state.staged_df["inferred_payee_clean"].map(
            lambda x: payee_map.get(x, {}).get("type")
        )
        
        st.session_state.wizard_step = 3
        st.rerun()

# -----------------------------------------------------
# STEP 3: REVIEW CATEGORIES
# -----------------------------------------------------
elif st.session_state.wizard_step == 3:
    st.header("Step 3: Review Categories")
    
    df = st.session_state.staged_df
    user_id = st.session_state.user_id
    
    # 1. Fetch Categories for User
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT name FROM categories WHERE user_id=?", (user_id,))
    existing_cats = [r[0] for r in c.fetchall()]
    
    # Seed Defaults if Empty
    if not existing_cats:
        default_cats = ["Housing", "Transport", "Food", "Utilities", "Insurance", "Medical", "Savings", "Debt", "Personal", "Income", "Other"]
        import uuid
        seed_data = [(str(uuid.uuid4()), user_id, cat, 'expense' if cat != 'Income' else 'income') for cat in default_cats]
        c.executemany("INSERT INTO categories (id, user_id, name, type) VALUES (?, ?, ?, ?)", seed_data)
        conn.commit()
        existing_cats = default_cats
        st.toast(f"Seeded {len(default_cats)} default categories for you!")
    
    conn.close()
    
    # Group by Resolved Payee
    cat_review_df = df.groupby("resolved_payee")[[
        "resolved_category", "resolved_type"
    ]].max().reset_index()
    
    st.info(f"Verify categories for {len(cat_review_df)} payees.")
    
    edited_cats = st.data_editor(
        cat_review_df,
        column_config={
            "resolved_payee": st.column_config.TextColumn("Payee", disabled=True),
            "resolved_category": st.column_config.SelectboxColumn("Category", options=existing_cats, required=True),
            "resolved_type": st.column_config.SelectboxColumn("Type", options=["Expense", "Income"])
        },
        use_container_width=True,
        hide_index=True,
        key="step3_editor"
    )
    
    if st.button("Confirm Categories & Final Review"):
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        
        # Update Master & Staging
        cat_map = {}
        for index, row in edited_cats.iterrows():
            payee = row["resolved_payee"]
            cat = row["resolved_category"]
            typ = row["resolved_type"]
            cat_map[payee] = {"category": cat, "type": typ}
            
            # Update Payee Master with FINAL category/type (User Scoped)
            c.execute("""
            UPDATE payee_master 
            SET category=?, txn_type=?
            WHERE payee_name=? AND user_id=?
            """, (cat, typ, payee, user_id))
            
        conn.commit()
        conn.close()
        
        # Apply to Staging
        st.session_state.staged_df["final_category"] = st.session_state.staged_df["resolved_payee"].map(
            lambda x: cat_map.get(x, {}).get("category")
        )
        st.session_state.staged_df["final_type"] = st.session_state.staged_df["resolved_payee"].map(
            lambda x: cat_map.get(x, {}).get("type")
        )
        
        st.session_state.wizard_step = 4
        st.rerun()

# -----------------------------------------------------
# STEP 4: FINAL COMMIT
# -----------------------------------------------------
elif st.session_state.wizard_step == 4:
    st.header("Step 4: Final Commit")
    
    df = st.session_state.staged_df
    user_id = st.session_state.user_id
    
    # Show Final Preview
    preview_df = df[[
        "txn_date", "description", "amount", 
        "resolved_payee", "final_category", "final_type"
    ]].rename(columns={
        "resolved_payee": "Payee", 
        "final_category": "Category",
        "final_type": "Type"
    })
    
    st.dataframe(preview_df)
    st.caption(f"Ready to insert {len(df)} transactions for user '{user_id}'.")
    
    col1, col2 = st.columns(2)
    with col1:
        if st.button("🚀 Commit Transactions", type="primary"):
            conn = sqlite3.connect(DB_PATH)
            
            # Prepare for insert
            df_to_insert = df.copy()
            df_to_insert["user_id"] = user_id
            df_to_insert["file_hash"] = st.session_state.get("current_file_hash")
            
            df_to_insert = df_to_insert.rename(columns={
                "resolved_payee": "payee",
                "final_category": "category",
                "final_type": "type"
            })
            
            # Select columns matching DB schema
            # Schema: user_id, txn_date, description, amount, debit, credit, balance, payee, category, type, row_hash, file_hash
            db_cols = ["user_id", "txn_date", "description", "amount", "debit", "credit", "balance", 
                       "payee", "category", "type", "row_hash", "file_hash"]
            
            # Ensure all columns exist (fill None if missing)
            for col in db_cols:
                if col not in df_to_insert.columns:
                    df_to_insert[col] = None
            
            final_insert = df_to_insert[db_cols]
            
            try:
                final_insert.to_sql("main_transactions", conn, if_exists="append", index=False)
                conn.commit()
                st.balloons()
                st.success(f"Successfully inserted {len(final_insert)} transactions for {user_id}!")
                
                # Reset Wizard
                st.session_state.staged_df = None
                st.session_state.wizard_step = 1
                
            except sqlite3.IntegrityError as e:
                st.error(f"Integrity Error: {e}")
            finally:
                conn.close()

    with col2:
        if st.button("Reset Wizard"):
            st.session_state.wizard_step = 1
            st.rerun()
