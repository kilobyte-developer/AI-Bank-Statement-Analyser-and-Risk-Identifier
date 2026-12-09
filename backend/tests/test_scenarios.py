import json
from decimal import Decimal
from pathlib import Path

from app.engines.emi_engine import detect_emis
from app.engines.foir_engine import calculate_foir
from app.engines.income_engine import analyze_income
from app.engines.risk_engine import detect_risks

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "scenarios.json").read_text(encoding="utf-8"))


def rows_for(name):
    return [
        {
            "transaction_date": row["date"],
            "description": row["description"],
            "credit": row.get("credit", "0"),
            "debit": row.get("debit", "0"),
            "closing_balance": row.get("balance"),
            "id": f"{name}-{index}",
        }
        for index, row in enumerate(FIXTURES[name].get("transactions", []))
    ]


def test_synthetic_income_scenarios_and_missed_months():
    regular = analyze_income(rows_for("regular_salary"))
    assert regular["recurring_monthly_income"] == FIXTURES["regular_salary"]["expected_monthly_income"]

    irregular = analyze_income(rows_for("irregular_income"))
    assert irregular["recurring_monthly_income"] == FIXTURES["irregular_income"]["expected_monthly_income"]

    missed = analyze_income(rows_for("missing_statement_period"))
    source = missed["recurring_sources"][0]
    assert source["missed_expected_credit_months"] == FIXTURES["missing_statement_period"]["expected_missing_credit_months"]

    transfer = analyze_income(rows_for("internal_transfer"))
    assert transfer["recurring_monthly_income"] == FIXTURES["internal_transfer"]["expected_income"]


def test_multiple_emi_and_observed_foir():
    result = detect_emis(rows_for("multiple_emis"))
    assert result["estimated_monthly_emi"] == FIXTURES["multiple_emis"]["expected_monthly_emi"]
    assert all(item["status"] == "OBSERVED" for item in result["obligations"])
    assert Decimal(calculate_foir("100000", result["estimated_monthly_emi"])["observed_foir_percent"]) == Decimal("23")


def test_risk_scenarios_have_expected_flags():
    scenarios = [
        "failed_emi_payment",
        "cheque_return",
        "sudden_large_deposit",
        "negative_balance",
    ]
    for name in scenarios:
        expected = FIXTURES[name]["expected_flag"]
        flags = detect_risks(name, rows_for(name))
        assert any(flag["flag_type"] == expected for flag in flags), name

    low_balances = FIXTURES["repeated_low_balances"]["daily_balances"]
    flags = detect_risks("low-balance", [], low_balances)
    assert any(flag["flag_type"] == FIXTURES["repeated_low_balances"]["expected_flag"] for flag in flags)
