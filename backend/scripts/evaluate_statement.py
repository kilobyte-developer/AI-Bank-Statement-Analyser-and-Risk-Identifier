import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.document_extractor import extract_document
from app.services.transaction_parser import parse_statement


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate extraction on a local statement without uploading it.")
    parser.add_argument("statement", type=Path)
    args = parser.parse_args()
    content = args.statement.read_bytes()
    pages = extract_document(args.statement.name, content)
    transactions = parse_statement(args.statement.name, content, pages)
    dates = [row["transaction_date"] for row in transactions]
    summary = {
        "filename": args.statement.name,
        "page_count": len(pages),
        "transaction_count": len(transactions),
        "transactions_with_balance": sum(row["closing_balance"] is not None for row in transactions),
        "date_range": [min(dates), max(dates)] if dates else None,
        "extraction_methods": sorted({page.method for page in pages} | {row["extraction_method"] for row in transactions}),
    }
    print(json.dumps(summary, indent=2))
    return 0 if transactions else 1


if __name__ == "__main__":
    raise SystemExit(main())
