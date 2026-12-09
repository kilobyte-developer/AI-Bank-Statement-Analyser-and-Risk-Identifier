import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.document_extractor import extract_document
from app.services.transaction_parser import parse_statement

FIELDS = [
    "transaction_date",
    "value_date",
    "description",
    "debit",
    "credit",
    "unclassified_amount",
    "closing_balance",
    "transaction_type",
    "category",
    "subcategory",
    "counterparty",
    "payment_reference",
    "source_page",
    "extraction_method",
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize a permitted local statement/dataset file to transaction CSV.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    output = args.output or args.input.with_name(f"{args.input.stem}.normalized.csv")
    if output.exists() and not args.overwrite:
        parser.error(f"{output} already exists; choose another path or pass --overwrite")

    content = args.input.read_bytes()
    pages = extract_document(args.input.name, content)
    transactions = parse_statement(args.input.name, content, pages)
    if not transactions:
        parser.error("No supported transaction rows were found; verify the dataset column names and formats.")
    with output.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(transactions)
    print(f"Normalized {len(transactions)} transactions to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
