from decimal import Decimal

from app.engines.foir_engine import calculate_foir
from app.engines.trust_engine import MIN_TRANSACTIONS, assess_creditworthiness

_RELIABLE_BALANCE = {
    "status": "RELIABLE",
    "period": {"from": "2025-01-01", "to": "2025-03-31"},
    "days_below_threshold": 0,
}
_ESTABLISHED_INCOME = {"recurring_monthly_income": "60000", "credit_consistency_ratio": 1.0}


def test_insufficient_transactions_skip_the_tier_entirely():
    result = assess_creditworthiness(_RELIABLE_BALANCE, _ESTABLISHED_INCOME, calculate_foir("60000", "10000"), [], MIN_TRANSACTIONS - 1)
    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["risk_tier"] is None
    assert result["warnings"]


def test_short_statement_period_skips_the_tier():
    balance = {**_RELIABLE_BALANCE, "period": {"from": "2025-01-01", "to": "2025-01-10"}}
    result = assess_creditworthiness(balance, _ESTABLISHED_INCOME, calculate_foir("60000", "10000"), [], MIN_TRANSACTIONS)
    assert result["status"] == "INSUFFICIENT_DATA"


def test_clean_statement_with_low_foir_is_low_risk():
    foir = calculate_foir("60000", "10000")
    result = assess_creditworthiness(_RELIABLE_BALANCE, _ESTABLISHED_INCOME, foir, [], MIN_TRANSACTIONS)
    assert result["status"] == "ASSESSED"
    assert result["risk_tier"] == "LOW"
    assert result["score"] == 100
    assert result["basis"] == "RULE_BASED"
    assert any(factor["factor"] == "RISK_FLAGS" and factor["signal"] == "POSITIVE" for factor in result["factors"])


def test_unestablished_income_forces_high_risk_regardless_of_score():
    foir = calculate_foir(None, "0")
    result = assess_creditworthiness(_RELIABLE_BALANCE, {"recurring_monthly_income": None, "credit_consistency_ratio": None}, foir, [], MIN_TRANSACTIONS)
    assert result["status"] == "ASSESSED"
    assert result["risk_tier"] == "HIGH"


def test_a_single_high_severity_flag_forces_high_risk_even_with_a_decent_score():
    foir = calculate_foir("60000", "5000")
    risks = [{"flag_type": "EMI_BOUNCE", "severity": "HIGH"}]
    result = assess_creditworthiness(_RELIABLE_BALANCE, _ESTABLISHED_INCOME, foir, risks, MIN_TRANSACTIONS)
    assert result["status"] == "ASSESSED"
    assert result["risk_tier"] == "HIGH"
    assert any(factor["factor"] == "RISK_FLAGS" and factor["signal"] == "NEGATIVE" for factor in result["factors"])


def test_high_foir_alone_pushes_the_tier_out_of_low_without_a_hard_override():
    foir = calculate_foir("60000", "45000")
    result = assess_creditworthiness(_RELIABLE_BALANCE, _ESTABLISHED_INCOME, foir, [], MIN_TRANSACTIONS)
    assert result["status"] == "ASSESSED"
    assert Decimal(foir["foir_percent"]) > 65
    assert result["risk_tier"] == "MEDIUM"
