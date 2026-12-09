from datetime import date
from decimal import Decimal, InvalidOperation

MIN_TRANSACTIONS = 15
MIN_PERIOD_DAYS = 25
HIGH_FLAG_PENALTY = 20
MEDIUM_FLAG_PENALTY = 8
LOW_FLAG_PENALTY = 3

RISK_TIER_LABELS = {
    "LOW": "Lower credit risk",
    "MEDIUM": "Moderate credit risk",
    "HIGH": "Higher credit risk",
}


def _decimal(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() else None
    except InvalidOperation:
        return None


def _factor(name: str, signal: str, detail: str, weight: int) -> dict:
    return {"factor": name, "signal": signal, "detail": detail, "weight": weight}


def assess_creditworthiness(
    balance: dict,
    income: dict,
    foir: dict,
    risks: list[dict],
    transaction_count: int,
) -> dict:
    """Rule-based, auditable credit-risk tier. Never produced by an LLM — every
    number here comes from the deterministic engines already run on this
    statement. This is evidence for a human reviewer, not a lending decision."""
    period = balance.get("period")
    if transaction_count < MIN_TRANSACTIONS or not period:
        return {
            "status": "INSUFFICIENT_DATA",
            "risk_tier": None,
            "risk_tier_label": None,
            "score": None,
            "factors": [],
            "basis": "RULE_BASED",
            "warnings": [
                f"Fewer than {MIN_TRANSACTIONS} transactions or no usable balance "
                "history were found, so a credit-risk tier was not computed."
            ],
        }
    period_days = (date.fromisoformat(period["to"]) - date.fromisoformat(period["from"])).days + 1
    if period_days < MIN_PERIOD_DAYS:
        return {
            "status": "INSUFFICIENT_DATA",
            "risk_tier": None,
            "risk_tier_label": None,
            "score": None,
            "factors": [],
            "basis": "RULE_BASED",
            "warnings": [
                f"The statement covers only {period_days} day(s); at least "
                f"{MIN_PERIOD_DAYS} are needed before a credit-risk tier is computed."
            ],
        }

    score = 100
    factors = []

    monthly_income = _decimal(income.get("recurring_monthly_income"))
    if monthly_income is None:
        score -= 30
        factors.append(
            _factor(
                "RECURRING_INCOME",
                "NEGATIVE",
                "No recurring monthly income could be established from this statement.",
                -30,
            )
        )
    else:
        consistency = income.get("credit_consistency_ratio") or 0
        if consistency >= 0.9:
            factors.append(
                _factor(
                    "RECURRING_INCOME",
                    "POSITIVE",
                    f"Recurring income established with {consistency:.0%} month-to-month consistency.",
                    0,
                )
            )
        elif consistency >= 0.6:
            score -= 8
            factors.append(
                _factor(
                    "RECURRING_INCOME",
                    "NEUTRAL",
                    f"Recurring income established but with gaps ({consistency:.0%} consistency).",
                    -8,
                )
            )
        else:
            score -= 15
            factors.append(
                _factor(
                    "RECURRING_INCOME",
                    "NEGATIVE",
                    f"Recurring income is inconsistent ({consistency:.0%} consistency).",
                    -15,
                )
            )

    foir_percent = _decimal(foir.get("foir_percent"))
    if foir.get("status") != "CALCULATED" or foir_percent is None:
        score -= 10
        factors.append(
            _factor("FOIR", "NEGATIVE", "FOIR could not be calculated because income was not established.", -10)
        )
    elif foir_percent <= 40:
        factors.append(
            _factor("FOIR", "POSITIVE", f"FOIR is {foir_percent:.1f}%, within a comfortable band (<=40%).", 0)
        )
    elif foir_percent <= 50:
        score -= 5
        factors.append(_factor("FOIR", "NEUTRAL", f"FOIR is {foir_percent:.1f}%, a moderate band (40-50%).", -5))
    elif foir_percent <= 65:
        score -= 15
        factors.append(_factor("FOIR", "NEGATIVE", f"FOIR is {foir_percent:.1f}%, a cautionary band (50-65%).", -15))
    else:
        score -= 30
        factors.append(
            _factor("FOIR", "NEGATIVE", f"FOIR is {foir_percent:.1f}%, above the commonly used 65% high-risk threshold.", -30)
        )

    if balance.get("status") != "RELIABLE":
        score -= 5
        factors.append(
            _factor(
                "BALANCE_DATA_QUALITY",
                "NEUTRAL",
                "The average balance could not be fully verified for every day of the statement period.",
                -5,
            )
        )
    days_below = balance.get("days_below_threshold") or 0
    if days_below >= 10:
        score -= 15
        factors.append(
            _factor("LOW_BALANCE_DAYS", "NEGATIVE", f"Balance stayed below the configured threshold on {days_below} day(s).", -15)
        )
    elif days_below >= 3:
        score -= 7
        factors.append(
            _factor("LOW_BALANCE_DAYS", "NEUTRAL", f"Balance dipped below the configured threshold on {days_below} day(s).", -7)
        )

    high = sum(1 for flag in risks if flag.get("severity") == "HIGH")
    medium = sum(1 for flag in risks if flag.get("severity") == "MEDIUM")
    low = sum(1 for flag in risks if flag.get("severity") == "LOW")
    score -= high * HIGH_FLAG_PENALTY + medium * MEDIUM_FLAG_PENALTY + low * LOW_FLAG_PENALTY
    if high:
        factors.append(_factor("RISK_FLAGS", "NEGATIVE", f"{high} high-severity risk flag(s) were raised on this statement.", -high * HIGH_FLAG_PENALTY))
    if medium:
        factors.append(_factor("RISK_FLAGS", "NEGATIVE", f"{medium} medium-severity risk flag(s) were raised on this statement.", -medium * MEDIUM_FLAG_PENALTY))
    if low:
        factors.append(_factor("RISK_FLAGS", "NEUTRAL", f"{low} low-severity risk flag(s) were raised on this statement.", -low * LOW_FLAG_PENALTY))
    if not risks:
        factors.append(_factor("RISK_FLAGS", "POSITIVE", "No rule-based risk flags were raised on this statement.", 0))

    score = max(0, min(100, score))
    hard_override = high >= 1 or monthly_income is None
    if hard_override or score < 50:
        tier = "HIGH"
    elif score < 75:
        tier = "MEDIUM"
    else:
        tier = "LOW"

    return {
        "status": "ASSESSED",
        "risk_tier": tier,
        "risk_tier_label": RISK_TIER_LABELS[tier],
        "score": score,
        "factors": factors,
        "basis": "RULE_BASED",
        "warnings": [],
    }
