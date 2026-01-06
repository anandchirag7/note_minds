import pdfplumber
import re
import json
from datetime import datetime
from typing import List, Dict

# -----------------------------
# Regex patterns
# -----------------------------
DATE_RE = re.compile(r"^\d{1,2}-\d{2}-\d{4}")
AMOUNT_RE = re.compile(r"([\d,]+\.\d{2})")

TABLE_HEADER_PATTERNS = [
    r"Summary of Accounts",
    r"ACCOUNT DETAILS",
    r"Statement of Transactions"
]

HEADER_RE = re.compile("|".join(TABLE_HEADER_PATTERNS), re.IGNORECASE)

KNOWN_MODES = {
    "MOBILE BANKING",
    "NET BANKING",
    "UPI",
    "IMPS",
    "NEFT",
    "RTGS",
    "ATM",
    "POS",
    "CHEQUE"
}

# -----------------------------
# Helpers
# -----------------------------
def extract_lines(pdf_path: str) -> List[str]:
    lines = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text(x_tolerance=2, y_tolerance=2)
            if not text:
                continue
            for line in text.split("\n"):
                clean = line.strip()
                if clean:
                    lines.append(clean)
    return lines


def detect_table_headers(lines: List[str]) -> List[Dict]:
    tables = []
    current = None

    for line in lines:
        if HEADER_RE.search(line):
            if current:
                tables.append(current)
            current = {
                "table_title": line,
                "rows": []
            }
        else:
            if current:
                current["rows"].append(line)

    if current:
        tables.append(current)

    return tables


# -----------------------------
# Transaction Table Parser
# -----------------------------
def parse_transaction_table(lines: List[str]) -> List[Dict]:
    txns = []
    current = None
    prev_balance = None

    for line in lines:
        # -------------------------
        # Transaction start
        # -------------------------
        if DATE_RE.match(line):
            if current:
                txns.append(current)

            parts = line.split()
            txn_date = datetime.strptime(parts[0], "%d-%m-%Y").date().isoformat()

            # -------- MODE detection (multi-word safe)
            mode = None
            description_start_idx = 1
            for i in range(1, min(5, len(parts))):
                candidate = " ".join(parts[1:i+1]).upper()
                if candidate in KNOWN_MODES:
                    mode = candidate
                    description_start_idx = i + 1

            remainder = " ".join(parts[description_start_idx:])

            current = {
                "txn_date": txn_date,
                "mode": mode,
                "description": remainder.strip(),
                "debit": None,
                "credit": None,
                "balance": None,
                "amount": None,
                "_done": False
            }
            continue

        if not current:
            continue

        # -------------------------
        # Amount extraction
        # -------------------------
        amounts = AMOUNT_RE.findall(line)
        if amounts and not current["_done"]:
            values = [float(a.replace(",", "")) for a in amounts]

            # ICICI invariant:
            # last number = balance
            # second last = txn amount (if exists)
            if len(values) >= 1:
                current["balance"] = values[-1]

            if len(values) >= 2:
                txn_amount = values[-2]

                # Credit / Debit inference
                # ICICI savings: default CREDIT unless known debit wording
                desc_upper = (current["description"] + " " + line).upper()

                if any(k in desc_upper for k in ["DR", "DEBIT", "WITHDRAWAL"]):
                    current["debit"] = txn_amount
                    current["amount"] = -txn_amount
                else:
                    current["credit"] = txn_amount
                    current["amount"] = txn_amount

            prev_balance = current["balance"]
            current["_done"] = True

            # Remove numeric values from line
            for amt in amounts:
                line = line.replace(amt, "")

        # -------------------------
        # Clean MODE words from description
        # -------------------------
        if current["mode"]:
            for m in current["mode"].split():
                line = re.sub(rf"\b{re.escape(m)}\b", "", line, flags=re.IGNORECASE)

        # -------------------------
        # Description continuation
        # -------------------------
        clean = line.strip()
        if clean:
            current["description"] += " " + clean

    if current:
        txns.append(current)

    # -------------------------
    # Cleanup
    # -------------------------
    final_txns = []
    for t in txns:
        t.pop("_done", None)
        t["description"] = t["description"].strip()

        # Guard against garbage rows
        if t["balance"] is None:
            continue
        if t["debit"] is None and t["credit"] is None:
            continue

        final_txns.append(t)

    return final_txns


# -----------------------------
# Generic Key-Value Table Parser
# -----------------------------
def parse_generic_table(lines: List[str]) -> List[Dict]:
    rows = []
    for line in lines:
        parts = re.split(r"\s{2,}", line)
        if len(parts) >= 2:
            rows.append({
                "key": parts[0].strip(),
                "value": " ".join(parts[1:]).strip()
            })
        else:
            rows.append({"raw": line})
    return rows


# -----------------------------
# Main Ingestion Function
# -----------------------------
def ingest_icici_pdf(pdf_path: str) -> Dict:
    lines = extract_lines(pdf_path)
    tables = detect_table_headers(lines)

    output_tables = []

    for table in tables:
        title = table["table_title"]
        rows = table["rows"]

        if "Statement of Transactions" in title:
            parsed = parse_transaction_table(rows)
            table_type = "transactions"
        else:
            parsed = parse_generic_table(rows)
            table_type = "summary"

        output_tables.append({
            "table_title": title,
            "table_type": table_type,
            "data": parsed
        })

    return {
        "bank": "ICICI",
        "source_file": pdf_path,
        "tables": output_tables
    }


# -----------------------------
# CLI
# -----------------------------
if __name__ == "__main__":
    pdf = "staement_icici.pdf"
    result = ingest_icici_pdf(pdf)

    with open("icici_parsed_tables.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)

    print("✅ ICICI PDF parsed successfully (final version)")
