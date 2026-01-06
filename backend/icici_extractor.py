# import pdfplumber
# import re
# import json
# from datetime import datetime
# from typing import List, Dict


# DATE_RE = re.compile(r"^\d{2}-\d{2}-\d{4}")
# AMOUNT_RE = re.compile(r"([\d,]+\.\d{2})")
# HEADER_RE = re.compile(r"DATE\s+MODE", re.IGNORECASE)


# def extract_lines_from_pdf(pdf_path: str) -> List[str]:
#     """Extract text lines from PDF preserving reading order."""
#     lines = []

#     with pdfplumber.open(pdf_path) as pdf:
#         for page in pdf.pages:
#             page_text = page.extract_text(x_tolerance=2, y_tolerance=2)
#             if not page_text:
#                 continue

#             for line in page_text.split("\n"):
#                 clean = line.strip()
#                 if clean:
#                     lines.append(clean)

#     return lines


# def parse_icici_lines(lines: List[str]) -> List[Dict]:
#     transactions = []
#     current_txn = None

#     for line in lines:
#         # Skip headers
#         if HEADER_RE.search(line):
#             continue

#         # Transaction start (DATE)
#         if DATE_RE.match(line):
#             if current_txn:
#                 transactions.append(current_txn)

#             parts = line.split()
#             txn_date = datetime.strptime(parts[0], "%d-%m-%Y").date().isoformat()
#             description = " ".join(parts[1:])

#             current_txn = {
#                 "txn_date": txn_date,
#                 "description": description.strip(),
#                 "debit": None,
#                 "credit": None,
#                 "balance": None,
#                 "amount": None
#             }
#             continue

#         # Amount line (usually last line of txn)
#         amounts = AMOUNT_RE.findall(line)
#         if amounts and current_txn:
#             values = [float(a.replace(",", "")) for a in amounts]

#             # Balance is always the last number
#             current_txn["balance"] = values[-1]

#             if len(values) >= 2:
#                 txn_amt = values[-2]

#                 # Infer debit / credit
#                 desc_upper = current_txn["description"].upper()
#                 if any(k in desc_upper for k in ["CR", "CREDIT", "SALARY", "REFUND"]):
#                     current_txn["credit"] = txn_amt
#                     current_txn["amount"] = txn_amt
#                 else:
#                     current_txn["debit"] = txn_amt
#                     current_txn["amount"] = -txn_amt

#             continue

#         # Continuation of description
#         if current_txn:
#             current_txn["description"] += " " + line

#     if current_txn:
#         transactions.append(current_txn)

#     return transactions


# def ingest_icici_pdf_to_json(pdf_path: str) -> Dict:
#     """
#     Full ICICI PDF ingestion pipeline.
#     Returns JSON-ready dict.
#     """
#     lines = extract_lines_from_pdf(pdf_path)
#     transactions = parse_icici_lines(lines)

#     return {
#         "bank": "ICICI",
#         "source_file": pdf_path,
#         "schema": ["txn_date", "description", "debit", "credit", "balance", "amount"],
#         "transactions": transactions
#     }




import pdfplumber
import re
import json
from datetime import datetime

DATE_RE = re.compile(r"^\d{2}-\d{2}-\d{4}")
AMOUNT_RE = re.compile(r"([\d,]+\.\d{2})")
HEADER_RE = re.compile(r"DATE\s+MODE", re.IGNORECASE)


def ingest_icici_pdf_to_json(pdf_path: str):
    transactions = []
    current = None

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text(x_tolerance=2, y_tolerance=2)
            if not text:
                continue

            for raw_line in text.split("\n"):
                line = raw_line.strip()
                if not line:
                    continue

                # Skip headers
                if HEADER_RE.search(line):
                    continue

                # -------------------------
                # Transaction start
                # -------------------------
                if DATE_RE.match(line):
                    if current:
                        transactions.append(current)

                    parts = line.split()
                    txn_date = datetime.strptime(parts[0], "%d-%m-%Y").date().isoformat()

                    rest = " ".join(parts[1:])

                    current = {
                        "txn_date": txn_date,
                        "description": "",
                        "debit": None,
                        "credit": None,
                        "balance": None,
                        "amount": None,
                        "_amount_extracted": False
                    }

                    if rest:
                        line = rest
                    else:
                        continue

                if not current:
                    continue

                # -------------------------
                # Amount extraction (ANY line)
                # -------------------------
                amounts = AMOUNT_RE.findall(line)

                if amounts and not current["_amount_extracted"]:
                    values = [float(a.replace(",", "")) for a in amounts]

                    # Balance = last value
                    current["balance"] = values[-1]

                    if len(values) >= 2:
                        txn_amt = values[-2]
                        desc_upper = current["description"].upper() + " " + line.upper()

                        if any(k in desc_upper for k in [" CR", "CREDIT", "REFUND", "SALARY"]):
                            current["credit"] = txn_amt
                            current["amount"] = txn_amt
                        else:
                            current["debit"] = txn_amt
                            current["amount"] = -txn_amt

                    current["_amount_extracted"] = True

                    # Remove amount text from description
                    for amt in amounts:
                        line = line.replace(amt, "")

                # -------------------------
                # Description accumulation
                # -------------------------
                clean = line.strip()
                if clean:
                    current["description"] += " " + clean

    if current:
        transactions.append(current)

    # Cleanup internal flags
    for t in transactions:
        t.pop("_amount_extracted", None)
        t["description"] = t["description"].strip()

    return {
        "bank": "ICICI",
        "source_file": pdf_path,
        "transactions": transactions
    }


# -------------------------
# CLI / Test Usage
# -------------------------
if __name__ == "__main__":
    pdf_file = "staement_icici.pdf"  # <-- change this
    output = ingest_icici_pdf_to_json(pdf_file)

    with open("icici_transactions.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print("✅ ICICI statement parsed successfully")
