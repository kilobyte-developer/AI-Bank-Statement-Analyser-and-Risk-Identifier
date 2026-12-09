from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.gemini_service import Classification, UnusualTransactionFlag

client = TestClient(app)
SAMPLE_DATA = Path(__file__).resolve().parents[2] / "sample_data"


class OfflineGemini:
    def configured(self):
        return False


def test_health_and_dashboard_are_available():
    assert client.get("/health").json() == {"status": "ok"}
    response = client.get("/")
    assert response.status_code == 200
    assert "Bank Statement Analyzer" in response.text
    assert "access token" not in response.text.lower()


def test_statement_endpoints_require_authentication():
    response = client.get("/api/v1/statements")
    assert response.status_code == 401


def test_public_config_does_not_expose_service_role_key():
    response = client.get("/api/config")
    assert response.status_code == 200
    assert "supabase_url" in response.json()
    assert "supabase_anon_key" in response.json()
    assert "supabase_service_role_key" not in response.json()


def test_csv_upload_returns_analysis_without_supabase_login(monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    csv = (
        "Date,Narration,Debit,Credit,Balance\n"
        "01/01/2025,SALARY ACME,0,50000,50000\n"
        "02/01/2025,Groceries,5000,0,45000\n"
    )
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["transaction_count"] == 2
    assert data["summary"]["total_credits"] == "50000"
    assert data["summary"]["total_debits"] == "5000"
    assert data["transactions"][0]["category"] == "UNKNOWN"
    assert data["ai_assistance"]["status"] == "UNAVAILABLE"
    assert data["ai_assistance"]["classification_status"] == "SKIPPED"
    assert data["ai_assistance"]["average_balance_estimate_status"] == "SKIPPED"


def test_llm_enriches_categories_and_explanations_without_changing_calculations(monkeypatch):
    class AvailableGemini:
        def configured(self):
            return True

        async def classify(self, descriptions):
            return [
                Classification(index=0, category="INCOME", confidence=0.93),
                Classification(index=1, category="FOOD", confidence=0.88),
            ]

        async def explain(self, facts):
            assert facts["statement_metrics_calculated_by_backend"]["total_credits"] == "50000"
            assert facts["statement_metrics_calculated_by_backend"]["observed_foir_percent"] is None
            return "Salary credit and grocery debit observed."

        async def calculate_average_balance(self, daily_balances):
            assert daily_balances == [
                {"date": "2025-01-01", "balance": "50000"},
                {"date": "2025-01-02", "balance": "45000"},
            ]
            return "47500"

        async def detect_unusual_transactions(self, transactions, statement_totals=None):
            assert statement_totals["total_credits"] == "50000"
            assert statement_totals["total_debits"] == "5000"
            return []

    monkeypatch.setattr("app.main.GeminiService", AvailableGemini)
    csv = (
        "Date,Narration,Debit,Credit,Balance\n"
        "01/01/2025,SALARY ACME,0,50000,50000\n"
        "02/01/2025,Groceries,5000,0,45000\n"
    )
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["transactions"][0]["category"] == "INCOME"
    assert data["transactions"][1]["category"] == "FOOD"
    assert data["transactions"][0]["classification_source"] == "GEMINI"
    assert data["summary"]["total_credits"] == "50000"
    assert data["foir"]["status"] == "UNAVAILABLE"
    assert data["ai_assistance"]["short_report"] == "Salary credit and grocery debit observed."
    assert data["ai_assistance"]["classification_status"] == "COMPLETED"
    assert data["ai_assistance"]["average_balance_estimate"] == "47500"
    assert data["ai_assistance"]["average_balance_estimate_status"] == "COMPLETED"
    assert data["ai_assistance"]["unusual_transactions"] == []
    assert data["ai_assistance"]["unusual_transactions_status"] == "COMPLETED"
    assert data["summary"]["ai_unusual_transaction_count"] == 0
    assert data["verified_details"]["average_monthly_balance"] is None


def test_short_report_still_runs_when_classification_fails(monkeypatch):
    class PartialGemini:
        def configured(self):
            return True

        async def classify(self, descriptions):
            return None

        async def explain(self, facts):
            assert facts["statement_metrics_calculated_by_backend"]["total_credits"] == "50000"
            return "A short report using verified figures."

        async def calculate_average_balance(self, daily_balances):
            return "50000"

        async def detect_unusual_transactions(self, transactions, statement_totals=None):
            return None

    monkeypatch.setattr("app.main.GeminiService", PartialGemini)
    csv = (
        "Date,Narration,Debit,Credit,Balance\n"
        "01/01/2025,SALARY ACME,0,50000,50000\n"
    )
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ai_assistance"]["classification_status"] == "FAILED"
    assert data["ai_assistance"]["short_report"] == "A short report using verified figures."
    assert data["ai_assistance"]["average_balance_estimate_status"] == "COMPLETED"
    assert data["ai_assistance"]["unusual_transactions_status"] == "FAILED"
    assert data["ai_assistance"]["unusual_transactions"] == []
    assert data["summary"]["total_credits"] == "50000"


def test_ai_flags_unusual_transaction_without_altering_verified_risk_flags(monkeypatch):
    class UnusualFlaggingGemini:
        def configured(self):
            return True

        async def classify(self, descriptions):
            return [Classification(index=0, category="INCOME", confidence=0.9)]

        async def explain(self, facts):
            assert facts["ai_flagged_unusual_transaction_count"] == 1
            return "A short report."

        async def calculate_average_balance(self, daily_balances):
            return "50000"

        async def detect_unusual_transactions(self, transactions, statement_totals=None):
            assert statement_totals["total_credits"] == "50000"
            return [
                UnusualTransactionFlag(
                    index=0,
                    severity="HIGH",
                    reason="This credit is unusually large relative to typical activity.",
                    confidence=0.7,
                )
            ]

    monkeypatch.setattr("app.main.GeminiService", UnusualFlaggingGemini)
    csv = (
        "Date,Narration,Debit,Credit,Balance\n"
        "01/01/2025,SALARY ACME,0,50000,50000\n"
    )
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    flagged = data["ai_assistance"]["unusual_transactions"]
    assert data["ai_assistance"]["unusual_transactions_status"] == "COMPLETED"
    assert len(flagged) == 1
    assert flagged[0]["transaction_id"] == data["transactions"][0]["id"]
    assert flagged[0]["severity"] == "HIGH"
    assert flagged[0]["source"] == "GEMINI_AI_ADVISORY"
    assert data["summary"]["ai_unusual_transaction_count"] == 1
    # The rule-based risk engine is untouched by the AI-flagged observation above.
    assert data["summary"]["risk_flag_count"] == len(data["analysis"]["risks"])
    assert data["analysis"]["risks"] == []


def test_local_upload_rejects_files_without_transactions():
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("empty.csv", "not a bank statement\n", "text/csv")},
    )
    assert response.status_code == 422


def test_credit_assessment_is_computed_for_a_realistic_statement(monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    content = (SAMPLE_DATA / "synthetic_user_01.csv").read_bytes()
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("synthetic_user_01.csv", content, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    assessment = data["credit_assessment"]
    assert assessment["status"] == "ASSESSED"
    assert assessment["risk_tier"] in {"LOW", "MEDIUM", "HIGH"}
    assert assessment["basis"] == "RULE_BASED"
    assert assessment["ai_conclusion"]["status"] == "NOT_CONFIGURED"
    assert data["summary"]["risk_tier"] == assessment["risk_tier"]
    assert data["analysis"]["transaction_profile"]["credit"]["count"] > 0
    assert data["analysis"]["transaction_profile"]["debit"]["count"] > 0


def test_pdf_statements_are_now_accepted_by_the_local_upload_flow(monkeypatch):
    import pymupdf as fitz

    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "01/01/2025  SALARY ACME  50000.00  CR")
    page.insert_text((72, 92), "05/01/2025  Groceries  5000.00  DR")
    pdf_bytes = document.tobytes()
    document.close()
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("statement.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["transaction_count"] == 2
    assert data["summary"]["total_credits"] == "50000.00"
    assert data["summary"]["total_debits"] == "5000.00"
