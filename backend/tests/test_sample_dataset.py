from pathlib import Path

from app.engines.balance_engine import calculate_balances
from app.engines.emi_engine import detect_emis
from app.engines.income_engine import analyze_income
from app.engines.risk_engine import detect_risks
from app.services.document_extractor import extract_document
from app.services.transaction_parser import parse_statement

DATASET = Path(__file__).resolve().parents[2] / "sample_data"


def load_user(number):
    path = DATASET / f"synthetic_user_{number:02d}.csv"
    content = path.read_bytes()
    return parse_statement(path.name, content, extract_document(path.name, content))


def test_dataset_has_100_transactions_for_each_of_ten_users():
    files = sorted(DATASET.glob("synthetic_user_*.csv"))
    assert len(files) == 10
    for number, path in enumerate(files, start=1):
        assert path.name == f"synthetic_user_{number:02d}.csv"
        assert len(load_user(number)) == 100


def test_dataset_scenarios_cover_income_emi_transfers_and_risk():
    regular_income = analyze_income(load_user(1))
    assert regular_income["recurring_monthly_income"] == "68000.00"
    assert detect_emis(load_user(7))["estimated_monthly_emi"] == "31800.00"
    assert analyze_income(load_user(8))["recurring_monthly_income"] is None

    return_flags = {item["flag_type"] for item in detect_risks("user-4", load_user(4))}
    assert {"CHEQUE_RETURN", "EMI_BOUNCE"}.issubset(return_flags)

    rapid_flags = {item["flag_type"] for item in detect_risks("user-5", load_user(5))}
    assert {"SUDDEN_DEPOSIT", "RAPID_MONEY_MOVEMENT"}.issubset(rapid_flags)

    low_balance = load_user(6)
    daily = calculate_balances(low_balance)["daily_balances"]
    assert any(item["flag_type"] == "LOW_BALANCE" for item in detect_risks("user-6", low_balance, daily))

    cash_flags = {item["flag_type"] for item in detect_risks("user-9", load_user(9))}
    assert "CASH_DEPOSIT_PATTERN" in cash_flags

    negative_flags = {item["flag_type"] for item in detect_risks("user-10", load_user(10))}
    assert "NEGATIVE_BALANCE" in negative_flags
