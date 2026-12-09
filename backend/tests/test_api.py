import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.gemini_service import Classification, UnusualTransactionFlag

client = TestClient(app)
SAMPLE_DATA = Path(__file__).resolve().parents[2] / "sample_data"


class OfflineGemini:
    def configured(self):
        return False


class FakeResult:
    def __init__(self, data, count=None):
        self.data = data
        self.count = count


class FakeQuery:
    """A minimal in-memory stand-in for the supabase-py query builder, covering
    only the chains app.main actually calls (table/select/insert/upsert/update/
    eq/order/range/maybe_single/execute), so tests never touch a real Supabase
    project."""

    def __init__(self, store, table_name):
        self.store = store
        self.table_name = table_name
        self._filters = []
        self._order_field = None
        self._desc = False
        self._range = None
        self._single = False
        self._count_requested = False
        self._mode = "select"
        self._payload = None
        self._on_conflict = None

    def select(self, *_args, count=None, **_kwargs):
        self._mode = "select"
        self._count_requested = count is not None
        return self

    def insert(self, payload):
        self._mode = "insert"
        self._payload = payload
        return self

    def upsert(self, payload, on_conflict=None):
        self._mode = "upsert"
        self._payload = payload
        self._on_conflict = on_conflict
        return self

    def update(self, payload):
        self._mode = "update"
        self._payload = payload
        return self

    def eq(self, field, value):
        self._filters.append((field, value))
        return self

    def order(self, field, desc=False):
        self._order_field = field
        self._desc = desc
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def maybe_single(self):
        self._single = True
        return self

    def _matches(self, row):
        return all(row.get(field) == value for field, value in self._filters)

    def execute(self):
        table = self.store.setdefault(self.table_name, [])
        if self._mode == "insert":
            rows = self._payload if isinstance(self._payload, list) else [self._payload]
            for row in rows:
                table.append(dict(row))
            return FakeResult(rows)
        if self._mode == "upsert":
            key = self._on_conflict
            existing = next((row for row in table if row.get(key) == self._payload.get(key)), None)
            if existing is not None:
                existing.update(self._payload)
            else:
                table.append(dict(self._payload))
            return FakeResult([self._payload])
        if self._mode == "update":
            matched = [row for row in table if self._matches(row)]
            for row in matched:
                row.update(self._payload)
            return FakeResult(matched)
        matched = [row for row in table if self._matches(row)]
        count = len(matched) if self._count_requested else None
        if self._order_field:
            matched = sorted(
                matched,
                key=lambda row: (row.get(self._order_field) is None, row.get(self._order_field)),
                reverse=self._desc,
            )
        if self._range:
            start, end = self._range
            matched = matched[start:end + 1]
        if self._single:
            return FakeResult(matched[0] if matched else None, count)
        return FakeResult(matched, count)


class FakeSupabaseClient:
    def __init__(self):
        self.store: dict[str, list[dict]] = {}

    def table(self, name):
        return FakeQuery(self.store, name)


@pytest.fixture
def fake_supabase(monkeypatch):
    fake_client = FakeSupabaseClient()
    monkeypatch.setattr("app.main.get_supabase", lambda: fake_client)
    monkeypatch.setattr("app.services.supabase_store.get_supabase", lambda: fake_client)
    return fake_client


def test_health_dashboard_and_admin_console_are_available():
    assert client.get("/health").json() == {"status": "ok"}
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "Bank Statement Analyzer" in dashboard.text
    admin = client.get("/admin")
    assert admin.status_code == 200
    assert "Admin" in admin.text


def test_analyze_requires_an_account_number(fake_supabase):
    response = client.post(
        "/api/v1/analyze",
        files={"file": ("statement.csv", "Date,Narration,Debit,Credit,Balance\n", "text/csv")},
    )
    assert response.status_code == 422


def test_analyze_rejects_a_malformed_account_number(fake_supabase):
    response = client.post(
        "/api/v1/analyze",
        data={"account_number": "ab !@#"},
        files={"file": ("statement.csv", "Date,Narration,Debit,Credit,Balance\n", "text/csv")},
    )
    assert response.status_code == 422


def test_csv_upload_returns_and_persists_analysis(fake_supabase, monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    csv = (
        "Date,Narration,Debit,Credit,Balance\n"
        "01/01/2025,SALARY ACME,0,50000,50000\n"
        "02/01/2025,Groceries,5000,0,45000\n"
    )
    response = client.post(
        "/api/v1/analyze",
        data={"account_number": "ACC1001"},
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["account_number"] == "ACC1001"
    assert data["transaction_count"] == 2
    assert data["summary"]["total_credits"] == "50000"
    assert data["summary"]["total_debits"] == "5000"
    assert data["transactions"][0]["category"] == "UNKNOWN"
    assert data["ai_assistance"]["status"] == "UNAVAILABLE"

    assert len(fake_supabase.store["accounts"]) == 1
    assert fake_supabase.store["accounts"][0]["account_number"] == "ACC1001"
    assert fake_supabase.store["accounts"][0]["total_statements"] == 1
    assert len(fake_supabase.store["bank_statements"]) == 1
    assert len(fake_supabase.store["transactions"]) == 2
    assert len(fake_supabase.store["credit_assessments"]) == 1


def test_llm_enriches_categories_and_explanations_without_changing_calculations(fake_supabase, monkeypatch):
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
        data={"account_number": "ACC1002"},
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
    assert data["ai_assistance"]["unusual_transactions"] == []
    assert data["summary"]["ai_unusual_transaction_count"] == 0
    assert data["verified_details"]["average_monthly_balance"] is None


def test_short_report_still_runs_when_classification_fails(fake_supabase, monkeypatch):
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
        data={"account_number": "ACC1003"},
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ai_assistance"]["classification_status"] == "FAILED"
    assert data["ai_assistance"]["short_report"] == "A short report using verified figures."
    assert data["ai_assistance"]["unusual_transactions_status"] == "FAILED"
    assert data["summary"]["total_credits"] == "50000"


def test_ai_flags_unusual_transaction_without_altering_verified_risk_flags(fake_supabase, monkeypatch):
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
        data={"account_number": "ACC1004"},
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    flagged = data["ai_assistance"]["unusual_transactions"]
    assert len(flagged) == 1
    assert flagged[0]["transaction_id"] == data["transactions"][0]["id"]
    assert flagged[0]["severity"] == "HIGH"
    assert flagged[0]["source"] == "GEMINI_AI_ADVISORY"
    assert data["summary"]["ai_unusual_transaction_count"] == 1
    assert data["summary"]["risk_flag_count"] == len(data["analysis"]["risks"])
    assert data["analysis"]["risks"] == []
    assert len(fake_supabase.store["unusual_transactions"]) == 1


def test_local_upload_rejects_files_without_transactions(fake_supabase):
    response = client.post(
        "/api/v1/analyze",
        data={"account_number": "ACC1005"},
        files={"file": ("empty.csv", "not a bank statement\n", "text/csv")},
    )
    assert response.status_code == 422


def test_credit_assessment_is_computed_and_persisted_for_a_realistic_statement(fake_supabase, monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    content = (SAMPLE_DATA / "synthetic_user_01.csv").read_bytes()
    response = client.post(
        "/api/v1/analyze",
        data={"account_number": "ACC1006"},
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

    persisted = fake_supabase.store["credit_assessments"][0]
    assert persisted["account_number"] == "ACC1006"
    assert persisted["risk_tier"] == assessment["risk_tier"]
    assert persisted["score"] == assessment["score"]
    account = fake_supabase.store["accounts"][0]
    assert account["latest_risk_tier"] == assessment["risk_tier"]
    assert account["latest_credit_score"] == assessment["score"]


def test_pdf_statements_are_accepted_by_the_upload_flow(fake_supabase, monkeypatch):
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
        data={"account_number": "ACC1007"},
        files={"file": ("statement.pdf", pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["transaction_count"] == 2
    assert data["summary"]["total_credits"] == "50000.00"
    assert data["summary"]["total_debits"] == "5000.00"


def test_low_balance_episodes_are_counted_and_persisted(fake_supabase, monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    csv = (
        "Date,Narration,Debit,Credit,Balance\n"
        "01/01/2025,Opening,0,500,500\n"
        "02/01/2025,Groceries,100,0,400\n"
        "03/01/2025,Salary,0,5000,5000\n"
        "10/01/2025,Rent,4500,0,500\n"
        "12/01/2025,Bills,200,0,300\n"
    )
    response = client.post(
        "/api/v1/analyze",
        data={"account_number": "ACC1008"},
        files={"file": ("statement.csv", csv, "text/csv")},
    )
    assert response.status_code == 200
    data = response.json()
    episodes = data["analysis"]["low_balance_episodes"]
    assert len(episodes) == 2
    assert data["summary"]["low_balance_episode_count"] == 2
    assert len(fake_supabase.store["low_balance_episodes"]) == 2
    assert fake_supabase.store["bank_statements"][0]["low_balance_episode_count"] == 2


def test_account_endpoint_returns_statement_history(fake_supabase, monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    csv = "Date,Narration,Debit,Credit,Balance\n01/01/2025,Salary,0,50000,50000\n"
    client.post("/api/v1/analyze", data={"account_number": "ACC1009"}, files={"file": ("a.csv", csv, "text/csv")})
    client.post("/api/v1/analyze", data={"account_number": "ACC1009"}, files={"file": ("b.csv", csv, "text/csv")})

    response = client.get("/api/v1/accounts/ACC1009")
    assert response.status_code == 200
    data = response.json()
    assert data["account"]["account_number"] == "ACC1009"
    assert data["account"]["total_statements"] == 2
    assert len(data["statements"]) == 2


def test_statement_detail_endpoint_returns_full_breakdown(fake_supabase, monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    csv = "Date,Narration,Debit,Credit,Balance\n01/01/2025,Salary,0,50000,50000\n"
    upload = client.post(
        "/api/v1/analyze", data={"account_number": "ACC1010"}, files={"file": ("a.csv", csv, "text/csv")}
    )
    statement_id = upload.json()["statement_id"]

    response = client.get(f"/api/v1/statements/{statement_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["statement"]["account_number"] == "ACC1010"
    assert len(data["transactions"]) == 1
    assert data["credit_assessment"] is not None


def test_list_accounts_returns_every_account(fake_supabase, monkeypatch):
    monkeypatch.setattr("app.main.GeminiService", OfflineGemini)
    csv = "Date,Narration,Debit,Credit,Balance\n01/01/2025,Salary,0,50000,50000\n"
    client.post("/api/v1/analyze", data={"account_number": "ACC2001"}, files={"file": ("a.csv", csv, "text/csv")})
    client.post("/api/v1/analyze", data={"account_number": "ACC2002"}, files={"file": ("b.csv", csv, "text/csv")})

    response = client.get("/api/v1/accounts")
    assert response.status_code == 200
    account_numbers = {item["account_number"] for item in response.json()["items"]}
    assert {"ACC2001", "ACC2002"}.issubset(account_numbers)


def test_unknown_account_returns_404(fake_supabase):
    response = client.get("/api/v1/accounts/NOACCOUNT123")
    assert response.status_code == 404


def test_unknown_statement_returns_404(fake_supabase):
    response = client.get(f"/api/v1/statements/{uuid.uuid4()}")
    assert response.status_code == 404
