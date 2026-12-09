from decimal import Decimal

import pytest

from app.engines.balance_engine import calculate_balances
from app.engines.emi_engine import detect_emis
from app.engines.foir_engine import calculate_foir
from app.engines.income_engine import analyze_income
from app.engines.risk_engine import detect_risks


def transaction(day, description, debit="0", credit="0", balance=None, identifier=None):
    return {
        "id": identifier,
        "transaction_date": day,
        "description": description,
        "debit": debit,
        "credit": credit,
        "closing_balance": balance,
    }


def test_amb_carries_forward_non_transaction_days_and_reconciles():
    rows = [
        transaction("2025-01-01", "Opening", credit="10000", balance="10000"),
        transaction("2025-01-03", "Groceries", debit="1000", balance="9000"),
    ]
    result = calculate_balances(rows)
    assert result["status"] == "PARTIAL"
    assert result["monthly_amb"] == [{
        "month": "2025-01",
        "amb": "9666.666666666666666666666667",
        "days_observed": 3,
        "days_in_month": 31,
        "is_partial_period": True,
    }]
    assert result["days_below_threshold"] == 0


def test_amb_is_unavailable_without_closing_balance_data():
    result = calculate_balances([transaction("2025-01-01", "Salary", credit="50000")])
    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["overall_average_balance"] is None


def test_full_month_balance_period_is_reliable():
    rows = [
        transaction("2025-01-01", "Opening", credit="10000", balance="10000"),
        transaction("2025-01-31", "Withdrawal", debit="1000", balance="9000"),
    ]
    result = calculate_balances(rows)
    assert result["status"] == "RELIABLE"
    assert result["monthly_amb"][0]["days_observed"] == 31
    assert result["monthly_amb"][0]["is_partial_period"] is False


def test_recurring_salary_is_estimated_but_transfers_are_excluded():
    rows = [
        transaction("2025-01-01", "SALARY ACME LTD", credit="50000", identifier="1"),
        transaction("2025-01-10", "SALARY REVERSAL", credit="50000", identifier="reversal"),
        transaction("2025-01-05", "OWN ACCOUNT TRANSFER", credit="25000", identifier="2"),
        transaction("2025-02-01", "SALARY ACME LTD", credit="50000", identifier="3"),
        transaction("2025-03-01", "SALARY ACME LTD", credit="50000", identifier="4"),
    ]
    result = analyze_income(rows)
    assert result["recurring_monthly_income"] == "50000"
    assert result["credit_consistency_ratio"] == 1
    assert result["monthly_credits"][0]["amount"] == "125000"


def test_emi_detection_requires_supporting_recurrence_or_explicit_loan():
    rows = [
        transaction("2025-01-05", "NACH HOME LOAN EMI XYZ", debit="12000", identifier="1"),
        transaction("2025-02-05", "NACH HOME LOAN EMI XYZ", debit="12000", identifier="2"),
        transaction("2025-03-05", "NACH HOME LOAN EMI XYZ", debit="12000", identifier="3"),
    ]
    result = detect_emis(rows)
    assert result["estimated_monthly_emi"] == "12000"
    assert result["obligations"][0]["status"] == "OBSERVED"


def test_foir_is_unavailable_when_income_is_not_reliable():
    result = calculate_foir(None, "10000", "5000")
    assert result["status"] == "UNAVAILABLE"
    assert result["foir_percent"] is None


def test_foir_uses_decimal_arithmetic():
    result = calculate_foir(Decimal("100000"), Decimal("20000"), Decimal("10000"))
    assert Decimal(result["foir_percent"]) == Decimal("30.000")
    assert Decimal(result["observed_foir_percent"]) == Decimal("20.000")


def test_risk_flags_include_transaction_evidence():
    rows = [
        transaction("2025-01-01", "SALARY", credit="40000", balance="40000", identifier="one"),
        transaction("2025-01-02", "CHQ RTN insufficient funds", debit="0", balance="40000", identifier="two"),
    ]
    flags = detect_risks("statement-id", rows)
    assert any(flag["flag_type"] == "CHEQUE_RETURN" and flag["transaction_id"] == "two" for flag in flags)
    assert all(flag["statement_id"] == "statement-id" for flag in flags)


def test_regular_monthly_emi_is_not_flagged_as_a_sudden_withdrawal():
    rows = [
        transaction("2025-01-05", "NACH HOME LOAN LENDER", debit="15000"),
        transaction("2025-02-05", "NACH HOME LOAN LENDER", debit="15000"),
        transaction("2025-03-05", "NACH HOME LOAN LENDER", debit="15000"),
    ]
    rows.extend(
        transaction(f"2025-03-{day:02d}", "GROCERY", debit="1000")
        for day in range(6, 15)
    )
    flags = detect_risks("statement-id", rows)
    assert not any(
        flag["flag_type"] == "SUDDEN_WITHDRAWAL"
        and flag["description"].startswith("NACH HOME LOAN")
        for flag in flags
    )
