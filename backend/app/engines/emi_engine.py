from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation


_LOAN_TERMS = ("emi", "loan repayment", "loan pmt", "home loan", "car loan", "vehicle loan", "personal loan")
_RAIL_TERMS = ("nach", "ecs", "ach")
_NON_LOAN = ("insurance", "credit card", "electricity", "utility", "subscription", "mobile", "broadband", "reversal", "refund")


def _monthly_interval(days: int) -> bool:
    months = max(1, round(days / 30.44))
    return months <= 6 and abs(days - months * 30.44) <= 10


def _money(value) -> Decimal:
    try:
        amount = Decimal(str(value or "0").replace(",", ""))
        return amount if amount.is_finite() else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def detect_emis(transactions: list[dict]) -> dict:
    candidates = []
    for row in transactions:
        if _money(row.get("debit")) <= 0:
            continue
        desc = str(row.get("description") or "").lower()
        if any(term in desc for term in _NON_LOAN):
            continue
        explicit = any(term in desc for term in _LOAN_TERMS)
        if explicit or any(term in desc for term in _RAIL_TERMS):
            candidates.append(row)

    groups = defaultdict(list)
    for row in candidates:
        desc = " ".join(str(row.get("description") or "").lower().split())
        key = desc[:70]
        groups[key].append(row)

    obligations = []
    for description, rows in groups.items():
        rows.sort(key=lambda row: str(row.get("transaction_date") or ""))
        dates = [date.fromisoformat(str(row["transaction_date"])[:10]) for row in rows if row.get("transaction_date")]
        explicit = any(term in description for term in _LOAN_TERMS)
        amounts = [_money(row.get("debit")) for row in rows]
        if len(rows) < 2 or not amounts or not all(
            Decimal("0.85") <= amount / amounts[0] <= Decimal("1.15") for amount in amounts
        ):
            continue
        intervals = [(right - left).days for left, right in zip(dates, dates[1:])]
        recurring_monthly = bool(intervals) and all(_monthly_interval(interval) for interval in intervals)
        if not recurring_monthly:
            continue
        missed = []
        for left, gap in zip(dates, intervals):
            skipped_months = max(0, round(gap / 30.44) - 1)
            for skipped in range(1, skipped_months + 1):
                missed.append(((left + timedelta(days=30 * skipped)).replace(day=1).isoformat(), "expected monthly payment not observed"))
        confidence = min(0.95, 0.62 + 0.1 * (len(rows) - 1) + (0.15 if explicit else 0))
        amount = sum(amounts, Decimal(0)) / len(rows)
        obligations.append(
            {
                "lender_name": str(rows[0].get("counterparty") or "Unidentified lender"),
                "description": rows[0].get("description"),
                "estimated_monthly_emi": str(amount),
                "first_observed": dates[0].isoformat() if dates else None,
                "last_observed": dates[-1].isoformat() if dates else None,
                "payment_frequency": "MONTHLY" if recurring_monthly else "UNCONFIRMED",
                "missed_payment_candidates": missed,
                "confidence": round(confidence, 2),
                "status": "OBSERVED",
                "transaction_ids": [row.get("id") for row in rows if row.get("id")],
            }
        )
    obligations.sort(key=lambda item: Decimal(item["estimated_monthly_emi"]), reverse=True)
    return {
        "obligations": obligations,
        "estimated_monthly_emi": str(sum((Decimal(item["estimated_monthly_emi"]) for item in obligations), Decimal(0))),
        "status": "OBSERVED" if obligations else "NOT_ESTABLISHED",
        "warnings": ["Liabilities are statement-observed candidates, not a complete debt report."] if obligations else [],
    }
