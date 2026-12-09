import csv
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO


DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y", "%Y-%m-%d", "%d %b %Y", "%d-%b-%Y")
ALIASES = {
    "transaction_date": ("transaction date", "txn date", "date", "posting date"),
    "value_date": ("value date", "val date"),
    "description": ("description", "narration", "particulars", "transaction details", "remarks"),
    "debit": ("debit", "withdrawal", "withdrawals", "dr", "debit amount"),
    "credit": ("credit", "deposit", "deposits", "cr", "credit amount"),
    "closing_balance": ("balance", "closing balance", "running balance"),
    "payment_reference": ("reference", "ref no", "utr", "cheque no"),
    "direction": ("type", "dr/cr", "debit/credit", "transaction type"),
}


def _date(value):
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError:
        return None


def _money(value):
    text = str(value or "").strip().replace("₹", "").replace("INR", "").replace(" ", "")
    if not text or text in {"-", "—", "NA", "N/A"}:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    text = re.sub(r"(?<=\d),(?=\d{2}(?:\.\d+)?$)", "", text) if "," in text else text
    text = text.replace(",", "")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    return -amount if negative else amount


def _key(value):
    return re.sub(r"[^a-z0-9 ]", "", str(value or "").lower()).strip()


def _column_map(headers):
    normalized = [_key(value) for value in headers]
    result = {}
    for field, names in ALIASES.items():
        for index, header in enumerate(normalized):
            if header in {_key(name) for name in names}:
                result[field] = index
                break
    if "transaction_date" not in result or "description" not in result:
        return None
    if "debit" not in result and "credit" not in result and "amount" not in normalized:
        return None
    if "amount" in normalized:
        result["amount"] = normalized.index("amount")
    return result


def _from_rows(rows, page_number=None, method="TABULAR"):
    rows = [list(row) for row in rows if row]
    header_index = next((i for i, row in enumerate(rows[:20]) if _column_map(row)), None)
    if header_index is None:
        return []
    mapping = _column_map(rows[header_index])
    parsed = []
    for row in rows[header_index + 1:]:
        if len(row) <= max(mapping.values()):
            continue
        date = _date(row[mapping["transaction_date"]])
        if not date:
            continue
        description = str(row[mapping["description"]] or "").strip()
        debit = _money(row[mapping["debit"]]) if "debit" in mapping else None
        credit = _money(row[mapping["credit"]]) if "credit" in mapping else None
        debit = abs(debit) if debit is not None else None
        credit = abs(credit) if credit is not None else None
        if "amount" in mapping and not (debit or credit):
            amount = _money(row[mapping["amount"]])
            direction = str(row[mapping["direction"]] or "").strip().lower() if "direction" in mapping else ""
            if amount is not None and direction in {"cr", "credit", "deposit"}:
                credit = abs(amount)
            elif amount is not None and direction in {"dr", "debit", "withdrawal"}:
                debit = abs(amount)
            elif amount is not None and amount < 0:
                debit = abs(amount)
        balance = _money(row[mapping["closing_balance"]]) if "closing_balance" in mapping else None
        if not description:
            continue
        unclassified_amount = None
        if "amount" in mapping and not debit and not credit:
            amount = _money(row[mapping["amount"]])
            unclassified_amount = str(abs(amount)) if amount is not None and amount != 0 else None
        parsed.append(
            {
                "transaction_date": date,
                "value_date": _date(row[mapping["value_date"]]) if "value_date" in mapping else None,
                "description": description,
                "debit": str(debit or Decimal(0)),
                "credit": str(credit or Decimal(0)),
                "closing_balance": str(balance) if balance is not None else None,
                "transaction_type": "UNKNOWN" if (debit and credit) or (not debit and not credit) else ("DEBIT" if debit else "CREDIT"),
                "unclassified_amount": unclassified_amount,
                "category": "UNKNOWN",
                "subcategory": None,
                "counterparty": None,
                "payment_reference": str(row[mapping["payment_reference"]]) if "payment_reference" in mapping else None,
                "source_page": page_number,
                "extraction_method": method,
                "classification_confidence": None,
                "classification_source": "PENDING_REVIEW",
            }
        )
    return parsed


def parse_statement(filename: str, content: bytes, extracted_pages: list) -> list[dict]:
    extension = filename.rsplit(".", 1)[-1].lower()
    rows = []
    if extension == "csv":
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin-1")
        rows = _from_rows(csv.reader(StringIO(text)), method="CSV")
    elif extension == "xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        for sheet in workbook.worksheets:
            parsed = _from_rows(sheet.iter_rows(values_only=True), method="XLSX")
            rows.extend(parsed)
    else:
        for page in extracted_pages:
            lines = [line.strip() for line in page.text.splitlines() if line.strip()]
            table_rows = []
            for line in lines:
                table_rows.append(re.split(r"\s{2,}|\t+", line))
            parsed = _from_rows(table_rows, page.page_number, page.method)
            rows.extend(parsed)
            if not parsed:
                rows.extend(_parse_labeled_lines(page.text, page.page_number, page.method))

    unique = []
    seen = set()
    for row in rows:
        key = (
            row["transaction_date"],
            row["description"].casefold(),
            row["debit"],
            row["credit"],
            row["unclassified_amount"],
            row["closing_balance"],
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    unique.sort(key=lambda row: row["transaction_date"])
    return unique


def _parse_labeled_lines(text: str, page_number: int, method: str) -> list[dict]:
    parsed = []
    pattern = re.compile(
        r"^\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s+(.+?)\s+([\d,]+(?:\.\d{1,2})?)\s*(DR|CR)\s*$",
        re.IGNORECASE,
    )
    for line in text.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        date, description, amount, direction = match.groups()
        normalized_date = _date(date)
        value = _money(amount)
        if not normalized_date or value is None:
            continue
        debit = value if direction.lower() == "dr" else Decimal(0)
        credit = value if direction.lower() == "cr" else Decimal(0)
        parsed.append(
            {
                "transaction_date": normalized_date,
                "value_date": None,
                "description": description,
                "debit": str(debit),
                "credit": str(credit),
                "closing_balance": None,
                "transaction_type": "DEBIT" if debit else "CREDIT",
                "unclassified_amount": None,
                "category": "UNKNOWN",
                "subcategory": None,
                "counterparty": None,
                "payment_reference": None,
                "source_page": page_number,
                "extraction_method": method,
                "classification_confidence": None,
                "classification_source": "PENDING_REVIEW",
            }
        )
    return parsed
