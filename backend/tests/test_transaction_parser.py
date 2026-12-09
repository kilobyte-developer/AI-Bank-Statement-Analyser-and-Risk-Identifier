from io import BytesIO

from openpyxl import Workbook

import pymupdf

from app.services.document_extractor import extract_document
from app.services.transaction_parser import parse_statement


def test_csv_parser_normalizes_indian_amounts_and_deduplicates():
    csv = b"Date,Narration,Debit,Credit,Balance\n01/01/2025,SALARY ACME,0,\"1,00,000.00\",\"1,00,000.00\"\n"
    rows = parse_statement("statement.csv", csv, [])
    assert len(rows) == 1
    assert rows[0]["credit"] == "100000.00"
    assert rows[0]["closing_balance"] == "100000.00"
    assert rows[0]["category"] == "UNKNOWN"


def test_parser_does_not_invent_direction_for_ambiguous_pdf_lines():
    from app.services.document_extractor import ExtractedPage

    rows = parse_statement("statement.pdf", b"", [ExtractedPage(1, "01/01/2025 Coffee Shop 250.00", "PDF_TEXT")])
    assert rows == []


def test_unknown_amount_direction_is_preserved_for_manual_review():
    csv = b"Date,Narration,Amount,Balance\n01/01/2025,POS TRANSACTION,250.00,1000.00\n"
    rows = parse_statement("statement.csv", csv, [])
    assert len(rows) == 1
    assert rows[0]["transaction_type"] == "UNKNOWN"
    assert rows[0]["unclassified_amount"] == "250.00"
    assert rows[0]["category"] == "UNKNOWN"


def test_xlsx_and_digital_pdf_extract_transactions():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Date", "Narration", "Debit", "Credit", "Balance"])
    sheet.append(["01/01/2025", "SALARY ACME", 0, 50000, 50000])
    xlsx = BytesIO()
    workbook.save(xlsx)
    xlsx_content = xlsx.getvalue()
    xlsx_pages = extract_document("statement.xlsx", xlsx_content)
    xlsx_rows = parse_statement("statement.xlsx", xlsx_content, xlsx_pages)
    assert xlsx_rows[0]["credit"] == "50000"
    assert xlsx_pages[0].method == "XLSX"

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((50, 50), "01/01/2025 SALARY ACME 50000 CR")
    pdf_content = document.tobytes()
    document.close()
    pages = extract_document("statement.pdf", pdf_content)
    pdf_rows = parse_statement("statement.pdf", pdf_content, pages)
    assert pdf_rows[0]["credit"] == "50000"
