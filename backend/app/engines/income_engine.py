from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from statistics import pstdev


_INTERNAL = ("transfer", "self transfer", "own account", "sweep", "imps self", "neft self")
_LOAN = ("loan disbursal", "loan disbursement", "loan credit")
_REVERSAL = ("reversal", "reversed", "chargeback", "refund")
_SALARY = ("salary", "payroll", "pay roll")
_RENT = ("rent received", "rental", "house rent")
_INTEREST = ("interest", "int.cr", "int credit")
_BUSINESS = ("invoice", "client payment", "merchant settlement", "business")


def _amount(value) -> Decimal:
    try:
        amount = Decimal(str(value or "0").replace(",", ""))
        return amount if amount.is_finite() else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def _kind(description: str) -> str:
    text = description.lower()
    if any(term in text for term in _INTERNAL):
        return "INTERNAL_TRANSFER"
    if any(term in text for term in _LOAN):
        return "LOAN_DISBURSEMENT"
    if any(term in text for term in _REVERSAL):
        return "REVERSAL"
    if any(term in text for term in _SALARY):
        return "SALARY"
    if any(term in text for term in _RENT):
        return "RENTAL_INCOME"
    if any(term in text for term in _INTEREST):
        return "INTEREST_INCOME"
    if any(term in text for term in _BUSINESS):
        return "BUSINESS_INCOME"
    if "cash" in text or "cash dep" in text:
        return "CASH_DEPOSIT"
    return "UNKNOWN_CREDIT"


def _source_key(kind: str, description: str) -> str:
    text = description.lower()
    text = re.sub(
        r"\b(?:salary|payroll|pay roll|rent received|rental|house rent|interest|int\.cr|int credit|invoice|client payment|merchant settlement|business)\b",
        " ",
        text,
    )
    text = re.sub(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", " ", text)
    text = re.sub(r"\b\d+\b", " ", text)
    text = " ".join(text.split())
    return f"{kind}:{text[:80] or 'unspecified source'}"


def _monthly_interval(days: int) -> bool:
    months = max(1, round(days / 30.44))
    return months <= 6 and abs(days - months * 30.44) <= 10


def analyze_income(transactions: list[dict]) -> dict:
    credits = [row for row in transactions if _amount(row.get("credit")) > 0]
    months = defaultdict(Decimal)
    debit_months = defaultdict(Decimal)
    groups = defaultdict(list)
    classified = []
    for row in transactions:
        day = str(row.get("transaction_date") or "")[:10]
        if len(day) >= 7 and _amount(row.get("debit")) > 0:
            debit_months[day[:7]] += _amount(row.get("debit"))
    for row in credits:
        day = str(row.get("transaction_date") or "")[:10]
        if len(day) < 7:
            continue
        month = day[:7]
        amount = _amount(row.get("credit"))
        text = str(row.get("description") or row.get("counterparty") or "").strip()
        kind = _kind(text)
        months[month] += amount
        classified.append({**row, "credit_kind": kind})
        if kind in {"SALARY", "BUSINESS_INCOME", "RENTAL_INCOME", "INTEREST_INCOME"}:
            key = (kind, _source_key(kind, text))
            groups[key].append((day, amount, row))

    sources = []
    for (kind, key), entries in groups.items():
        entries.sort(key=lambda item: item[0])
        amounts = [entry[1] for entry in entries]
        dates = [date.fromisoformat(entry[0]) for entry in entries]
        recurring = len(entries) >= 2 and all(
            Decimal("0.85") <= amount / amounts[0] <= Decimal("1.15") for amount in amounts
        )
        if len(dates) >= 2:
            intervals = [(right - left).days for left, right in zip(dates, dates[1:])]
            recurring = recurring and all(_monthly_interval(interval) for interval in intervals)
        if not recurring:
            continue
        received_months = {entry[0][:7] for entry in entries}
        start_year, start_month = dates[0].year, dates[0].month
        end_year, end_month = dates[-1].year, dates[-1].month
        possible_months = set()
        year, month = start_year, start_month
        while (year, month) <= (end_year, end_month):
            possible_months.add(f"{year:04d}-{month:02d}")
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        missed_months = sorted(possible_months - received_months)
        sources.append(
            {
                "source_type": kind,
                "description_key": key,
                "average_amount": str(sum(amounts, Decimal(0)) / len(amounts)),
                "observed_payments": len(entries),
                "consistency_ratio": round(len(received_months) / max(len(possible_months), 1), 4),
                "missed_expected_credit_instances": len(missed_months),
                "missed_expected_credit_months": missed_months,
                "first_observed": dates[0].isoformat(),
                "last_observed": dates[-1].isoformat(),
                "transaction_ids": [entry[2].get("id") for entry in entries if entry[2].get("id")],
            }
        )

    monthly_values = [float(value) for _, value in sorted(months.items())]
    verified = [source for source in sources if source["source_type"] in {"SALARY", "BUSINESS_INCOME", "RENTAL_INCOME"}]
    return {
        "monthly_credits": [{"month": month, "amount": str(amount)} for month, amount in sorted(months.items())],
        "monthly_debits": [{"month": month, "amount": str(amount)} for month, amount in sorted(debit_months.items())],
        "recurring_sources": sources,
        "recurring_monthly_income": str(sum((Decimal(source["average_amount"]) for source in verified), Decimal(0)))
        if verified
        else None,
        "credit_consistency_ratio": round(
            sum(source["consistency_ratio"] for source in verified) / len(verified), 4
        )
        if verified
        else None,
        "average_monthly_credits": str(sum(months.values(), Decimal(0)) / len(months)) if months else None,
        "income_variability": round(pstdev(monthly_values), 2) if len(monthly_values) > 1 else None,
        "last_observed_credit_date": max((str(row.get("transaction_date") or "") for row in credits), default=None),
        "classified_credits": classified,
        "warnings": [] if verified else ["Reliable recurring net income was not established from statement transactions."],
    }
