from collections import defaultdict
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation


def _money(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value).replace(",", ""))
        return amount if amount.is_finite() else None
    except InvalidOperation:
        return None


def calculate_balances(transactions: list[dict], threshold: Decimal = Decimal("1000")) -> dict:
    rows = sorted(
        transactions,
        key=lambda row: (str(row.get("transaction_date") or ""), str(row.get("created_at") or "")),
    )
    dated = [(row, _money(row.get("closing_balance"))) for row in rows]
    valid = [(row, balance) for row, balance in dated if row.get("transaction_date") and balance is not None]
    warnings = []
    if not valid:
        return {
            "status": "INSUFFICIENT_DATA",
            "monthly_amb": [],
            "daily_balances": [],
            "overall_average_balance": None,
            "minimum_balance": None,
            "maximum_balance": None,
            "days_below_threshold": None,
            "warnings": ["Closing balance data is not available."],
        }
    if len(valid) != len(rows):
        warnings.append("Some transactions do not have a usable closing balance; AMB may be incomplete.")

    daily = {}
    for row, balance in valid:
        day = date.fromisoformat(str(row["transaction_date"])[:10])
        daily[day] = balance

    ordered_days = sorted(daily)
    if len(rows) > 1:
        for previous, current in zip(rows, rows[1:]):
            prev_balance = _money(previous.get("closing_balance"))
            current_balance = _money(current.get("closing_balance"))
            debit = _money(current.get("debit")) or Decimal(0)
            credit = _money(current.get("credit")) or Decimal(0)
            if prev_balance is not None and current_balance is not None:
                # Reconciliation is meaningful only for consecutive posted rows.
                expected = prev_balance + credit - debit
                if abs(expected - current_balance) > Decimal("0.02"):
                    warnings.append("One or more transaction balances do not reconcile.")
                    break

    first, last = ordered_days[0], ordered_days[-1]
    carried = {}
    current_day = first
    closing = None
    while current_day <= last:
        if current_day in daily:
            closing = daily[current_day]
        if closing is not None:
            carried[current_day] = closing
        current_day += timedelta(days=1)

    month_days = defaultdict(list)
    for day, balance in carried.items():
        month_days[day.strftime("%Y-%m")].append(balance)
    monthly = [
        {
            "month": month,
            "amb": str(sum(values, Decimal(0)) / Decimal(len(values))),
            "days_observed": len(values),
            "days_in_month": monthrange(int(month[:4]), int(month[5:7]))[1],
            "is_partial_period": len(values) != monthrange(int(month[:4]), int(month[5:7]))[1],
        }
        for month, values in sorted(month_days.items())
    ]
    values = list(carried.values())
    partial_months = [item["month"] for item in monthly if item["is_partial_period"]]
    if partial_months:
        warnings.append("One or more calendar months are only partially covered by the statement period.")
    is_complete = (
        len(valid) == len(rows)
        and not any("do not reconcile" in warning for warning in warnings)
        and not partial_months
    )
    return {
        "status": "RELIABLE" if is_complete else "PARTIAL",
        "monthly_amb": monthly,
        "daily_balances": [{"date": day.isoformat(), "balance": str(balance)} for day, balance in sorted(carried.items())],
        "overall_average_balance": str(sum(values, Decimal(0)) / Decimal(len(values))) if is_complete else None,
        "minimum_balance": str(min(values)),
        "maximum_balance": str(max(values)),
        "days_below_threshold": sum(value < threshold for value in values),
        "threshold": str(threshold),
        "period": {"from": first.isoformat(), "to": last.isoformat()},
        "warnings": warnings,
    }


def detect_low_balance_episodes(daily_balances: list[dict], threshold: Decimal = Decimal("1000")) -> list[dict]:
    """Groups consecutive low-balance days (from calculate_balances' gap-free
    daily_balances) into episodes, so "how many times did this account go low"
    counts distinct dips rather than raw days below the threshold."""
    episodes = []
    current = None
    for row in daily_balances:
        balance = _money(row.get("balance"))
        day = row.get("date")
        if balance is not None and balance < threshold:
            if current is None:
                current = {"start_date": day, "end_date": day, "day_count": 1, "minimum_balance": balance}
            else:
                current["end_date"] = day
                current["day_count"] += 1
                current["minimum_balance"] = min(current["minimum_balance"], balance)
        elif current is not None:
            episodes.append(current)
            current = None
    if current is not None:
        episodes.append(current)
    return [{**episode, "minimum_balance": str(episode["minimum_balance"])} for episode in episodes]
