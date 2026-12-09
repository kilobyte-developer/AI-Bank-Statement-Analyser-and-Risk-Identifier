from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from statistics import median
from collections import defaultdict
from uuid import uuid4


_FAILURE = ("chq rtn", "cheque return", "cts return", "nach return", "ecs return", "ach return", "payment failed", "insufficient funds", "insufficient balance")
_CHEQUE = ("chq rtn", "cheque return", "cts return")
_EMI_FAILURE = ("nach return", "ecs return", "ach return", "loan repayment return", "emi bounce", "insufficient balance")
_CASH = ("cash dep", "cash deposit")
_TRANSFER = ("imps", "neft", "rtgs", "upi")


def _money(value) -> Decimal:
    try:
        return Decimal(str(value or "0").replace(",", ""))
    except InvalidOperation:
        return Decimal(0)


def _recurring_monthly_transaction_ids(transactions: list[dict], field: str) -> set[int]:
    groups = defaultdict(list)
    for row in transactions:
        amount = _money(row.get(field))
        if amount <= 0 or not row.get("transaction_date"):
            continue
        description = " ".join(str(row.get("description") or "").lower().split())
        groups[description].append((row, amount))

    recurring = set()
    for entries in groups.values():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda item: str(item[0]["transaction_date"]))
        amounts = [item[1] for item in entries]
        if not all(Decimal("0.85") <= value / amounts[0] <= Decimal("1.15") for value in amounts):
            continue
        try:
            dates = [datetime.fromisoformat(str(row["transaction_date"])[:10]) for row, _ in entries]
        except ValueError:
            continue
        intervals = [(right - left).days for left, right in zip(dates, dates[1:])]
        if intervals and all(25 <= interval <= 40 for interval in intervals):
            recurring.update(id(row) for row, _ in entries)
    return recurring


def _flag(statement_id, flag_type, severity, row=None, description="", evidence=None, confidence=0.8, rule=""):
    return {
        "id": str(uuid4()),
        "statement_id": statement_id,
        "flag_type": flag_type,
        "severity": severity,
        "transaction_id": (row or {}).get("id"),
        "amount": str(_money((row or {}).get("debit")) or _money((row or {}).get("credit"))) if row else None,
        "detection_date": (row or {}).get("transaction_date"),
        "description": description or (row or {}).get("description") or flag_type.replace("_", " ").title(),
        "evidence": evidence or {},
        "confidence": confidence,
        "detection_rule": rule,
        "status": "OPEN",
    }


def detect_risks(
    statement_id: str,
    transactions: list[dict],
    daily_balances: list[dict] | None = None,
    low_balance_threshold: Decimal = Decimal("1000"),
    sudden_multiplier: Decimal = Decimal("5"),
    sudden_minimum: Decimal = Decimal("10000"),
) -> list[dict]:
    flags = []
    failures = []
    credits = [_money(row.get("credit")) for row in transactions if _money(row.get("credit")) > 0]
    debits = [_money(row.get("debit")) for row in transactions if _money(row.get("debit")) > 0]
    credit_baseline = median(credits) if credits else Decimal(0)
    debit_baseline = median(debits) if debits else Decimal(0)
    recurring_credits = _recurring_monthly_transaction_ids(transactions, "credit")
    recurring_debits = _recurring_monthly_transaction_ids(transactions, "debit")

    ordered = sorted(transactions, key=lambda row: str(row.get("transaction_date") or ""))
    for row in ordered:
        description = str(row.get("description") or "").lower()
        if any(term in description for term in _FAILURE):
            failures.append(row)
            is_emi_failure = any(term in description for term in _EMI_FAILURE) and (
                "insufficient balance" not in description
                or any(term in description for term in ("loan", "emi", "nach", "ecs", "ach"))
            )
            kind = "CHEQUE_RETURN" if any(term in description for term in _CHEQUE) else (
                "EMI_BOUNCE" if is_emi_failure else "REPEATED_FAILED_PAYMENTS"
            )
            flags.append(
                _flag(statement_id, kind, "HIGH", row, evidence={"narration": row.get("description")}, confidence=0.95, rule="return_or_failed_payment_narration")
            )
        credit = _money(row.get("credit"))
        debit = _money(row.get("debit"))
        if id(row) not in recurring_credits and credit > 0 and credit_baseline > 0 and credit >= credit_baseline * sudden_multiplier and credit >= sudden_minimum:
            flags.append(
                _flag(statement_id, "SUDDEN_DEPOSIT", "MEDIUM", row, evidence={"credit": str(credit), "historical_median_credit": str(credit_baseline)}, rule="credit_exceeds_configured_median_multiplier_and_minimum")
            )
        if id(row) not in recurring_debits and debit > 0 and debit_baseline > 0 and debit >= debit_baseline * sudden_multiplier and debit >= sudden_minimum:
            flags.append(
                _flag(statement_id, "SUDDEN_WITHDRAWAL", "MEDIUM", row, evidence={"debit": str(debit), "historical_median_debit": str(debit_baseline)}, rule="debit_exceeds_configured_median_multiplier_and_minimum")
            )
        if any(term in description for term in _CASH) and credit > 0:
            flags.append(_flag(statement_id, "CASH_DEPOSIT_PATTERN", "LOW", row, evidence={"narration": row.get("description")}, confidence=0.7, rule="cash_deposit_narration"))
        balance = _money(row.get("closing_balance"))
        if row.get("closing_balance") is not None and balance < 0:
            flags.append(_flag(statement_id, "NEGATIVE_BALANCE", "HIGH", row, evidence={"closing_balance": str(balance)}, rule="negative_closing_balance"))

    for index, credit_row in enumerate(ordered):
        amount = _money(credit_row.get("credit"))
        if amount <= 0 or amount < Decimal("10000"):
            continue
        try:
            credit_date = datetime.fromisoformat(str(credit_row["transaction_date"])[:10])
        except (KeyError, ValueError):
            continue
        for debit_row in ordered[index + 1:]:
            try:
                debit_date = datetime.fromisoformat(str(debit_row["transaction_date"])[:10])
            except (KeyError, ValueError):
                continue
            if debit_date - credit_date > timedelta(days=2):
                break
            debit = _money(debit_row.get("debit"))
            narration = str(debit_row.get("description") or "").lower()
            if debit >= amount * Decimal("0.8") and any(term in narration for term in _TRANSFER):
                flags.append(
                    _flag(statement_id, "RAPID_MONEY_MOVEMENT", "MEDIUM", debit_row, evidence={"preceding_credit_transaction_id": credit_row.get("id"), "preceding_credit": str(amount), "outgoing_debit": str(debit), "elapsed_days": (debit_date - credit_date).days}, rule="large_credit_followed_by_similar_transfer_within_2_calendar_days")
                )
                break

    balances = daily_balances or []
    low_days = [row for row in balances if _money(row.get("balance")) < low_balance_threshold]
    if len(low_days) >= 3:
        flags.append(
            _flag(statement_id, "LOW_BALANCE", "MEDIUM", description="Repeated daily balances below configured threshold.", evidence={"threshold": str(low_balance_threshold), "days_below": len(low_days), "dates": [row.get("date") for row in low_days]}, rule="at_least_3_daily_balances_below_threshold")
        )
    if len(failures) >= 2:
        flags.append(
            _flag(statement_id, "REPEATED_FAILED_PAYMENTS", "HIGH", description="Multiple payment failures were found.", evidence={"transaction_ids": [row.get("id") for row in failures if row.get("id")], "instances": len(failures)}, rule="at_least_2_return_or_failed_payment_narrations")
        )
    return flags
