from decimal import Decimal, InvalidOperation


def calculate_foir(
    monthly_income: Decimal | str | None,
    existing_emi: Decimal | str,
    proposed_emi: Decimal | str = "0",
) -> dict:
    try:
        income = Decimal(str(monthly_income)) if monthly_income is not None else None
        existing = Decimal(str(existing_emi))
        proposed = Decimal(str(proposed_emi))
    except InvalidOperation as exc:
        raise ValueError("FOIR amounts must be valid decimal values") from exc
    if not existing.is_finite() or not proposed.is_finite() or (income is not None and not income.is_finite()):
        raise ValueError("FOIR amounts must be finite decimal values")
    if existing < 0 or proposed < 0 or (income is not None and income <= 0):
        raise ValueError("FOIR amounts must be non-negative and income must be positive")
    if income is None:
        return {
            "status": "UNAVAILABLE",
            "foir_percent": None,
            "observed_foir_percent": None,
            "monthly_income_used": None,
            "existing_monthly_emi": str(existing),
            "proposed_emi": str(proposed),
            "warnings": ["FOIR is unavailable because reliable net monthly income could not be established."],
        }
    return {
        "status": "CALCULATED",
        "foir_percent": str((existing + proposed) / income * 100),
        "observed_foir_percent": str(existing / income * 100),
        "monthly_income_used": str(income),
        "existing_monthly_emi": str(existing),
        "proposed_emi": str(proposed),
        "liability_basis": "OBSERVED",
        "warnings": [],
    }
