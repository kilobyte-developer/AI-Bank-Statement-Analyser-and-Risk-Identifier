import logging
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from statistics import median, quantiles
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from postgrest.exceptions import APIError

from app.core.config import get_settings
from app.engines.balance_engine import calculate_balances, detect_low_balance_episodes
from app.engines.emi_engine import detect_emis
from app.engines.foir_engine import calculate_foir
from app.engines.income_engine import analyze_income
from app.engines.risk_engine import detect_risks
from app.engines.trust_engine import assess_creditworthiness
from app.services.document_extractor import extract_document
from app.services.gemini_service import GeminiService
from app.services.supabase_store import get_account_or_404, get_statement_or_404, get_supabase
from app.services.transaction_parser import parse_statement

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()
app = FastAPI(title="AI Bank Statement Analyzer", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.allowed_origins.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

_ACCOUNT_NUMBER_PATTERN = re.compile(r"^[A-Za-z0-9]{4,34}$")


def _normalize_account_number(raw: str) -> str:
    value = (raw or "").strip()
    if not _ACCOUNT_NUMBER_PATTERN.match(value):
        raise HTTPException(status_code=422, detail="Account number must be 4-34 letters/digits, with no spaces or symbols")
    return value


def _validate_upload(filename: str, content_type: str, content: bytes) -> None:
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    allowed = {"pdf", "jpg", "jpeg", "png", "csv", "xlsx"}
    if extension not in allowed:
        raise HTTPException(status_code=415, detail="Supported formats are PDF, JPG, PNG, CSV, and XLSX")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded statement is empty")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Uploaded statement exceeds the configured size limit")
    allowed_mimes = {
        "pdf": {"application/pdf"},
        "jpg": {"image/jpeg"},
        "jpeg": {"image/jpeg"},
        "png": {"image/png"},
        "csv": {"text/csv", "application/csv", "application/vnd.ms-excel"},
        "xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
    }
    if content_type != "application/octet-stream" and content_type not in allowed_mimes[extension]:
        raise HTTPException(status_code=415, detail="Uploaded content type does not match a supported format")
    if extension == "pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid PDF")
    if extension in {"jpg", "jpeg"} and not content.startswith(b"\xff\xd8"):
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid JPEG image")
    if extension == "png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid PNG image")
    if extension == "xlsx" and not content.startswith(b"PK"):
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid XLSX workbook")


def _amount_profile(amounts: list[Decimal]) -> dict:
    if not amounts:
        return {"count": 0, "min": None, "median": None, "p90": None, "max": None}
    ordered = sorted(amounts)
    p90 = quantiles(ordered, n=10)[8] if len(ordered) >= 2 else ordered[0]
    return {
        "count": len(ordered),
        "min": str(ordered[0]),
        "median": str(median(ordered)),
        "p90": str(p90),
        "max": str(ordered[-1]),
    }


async def _build_analysis(statement_id: str, transactions: list[dict]) -> dict:
    threshold = Decimal(str(settings.low_balance_threshold))
    balance = calculate_balances(transactions, threshold)
    income = analyze_income(transactions)
    emi = detect_emis(transactions)
    risks = detect_risks(
        statement_id,
        transactions,
        balance.get("daily_balances"),
        threshold,
        settings.risk_sudden_multiplier,
        settings.risk_sudden_minimum,
    )
    low_balance_episodes = detect_low_balance_episodes(balance.get("daily_balances", []), threshold)
    flows = {}
    for row in transactions:
        month = str(row.get("transaction_date") or "")[:7]
        if len(month) != 7:
            continue
        summary = flows.setdefault(month, {"credits": Decimal(0), "debits": Decimal(0)})
        summary["credits"] += Decimal(str(row.get("credit") or 0))
        summary["debits"] += Decimal(str(row.get("debit") or 0))
    monthly_cashflow = [
        {"month": month, "credits": str(values["credits"]), "debits": str(values["debits"])}
        for month, values in sorted(flows.items())
    ]
    transaction_profile = {
        "credit": _amount_profile([amount for row in transactions if (amount := Decimal(str(row.get("credit") or 0))) > 0]),
        "debit": _amount_profile([amount for row in transactions if (amount := Decimal(str(row.get("debit") or 0))) > 0]),
    }
    return {
        "balances": balance,
        "income": income,
        "emi": emi,
        "risks": risks,
        "monthly_cashflow": monthly_cashflow,
        "transaction_profile": transaction_profile,
        "low_balance_episodes": low_balance_episodes,
    }


def _insert_many(table: str, rows: list[dict]) -> None:
    if rows:
        get_supabase().table(table).insert(rows).execute()


def _persist_statement(
    account_number: str,
    statement_id: str,
    filename: str,
    transaction_rows: list[dict],
    analysis: dict,
    foir: dict,
    credit_assessment: dict,
    ai_assistance: dict,
) -> None:
    supabase = get_supabase()
    try:
        supabase.table("accounts").upsert({"account_number": account_number}, on_conflict="account_number").execute()
        credits = sum((Decimal(row["credit"]) for row in transaction_rows), Decimal(0))
        debits = sum((Decimal(row["debit"]) for row in transaction_rows), Decimal(0))
        supabase.table("bank_statements").insert(
            {
                "id": statement_id,
                "account_number": account_number,
                "original_filename": filename,
                "uploaded_at": datetime.now(timezone.utc).isoformat(),
                "transaction_count": len(transaction_rows),
                "analysis_period_start": transaction_rows[0]["transaction_date"],
                "analysis_period_end": transaction_rows[-1]["transaction_date"],
                "status": "COMPLETED",
                "total_credits": str(credits),
                "total_debits": str(debits),
                "average_monthly_balance": analysis["balances"]["overall_average_balance"],
                "balance_status": analysis["balances"]["status"],
                "recurring_monthly_income": analysis["income"].get("recurring_monthly_income"),
                "observed_monthly_emi": analysis["emi"].get("estimated_monthly_emi"),
                "observed_foir_percent": foir.get("observed_foir_percent"),
                "risk_flag_count": len(analysis["risks"]),
                "low_balance_episode_count": len(analysis["low_balance_episodes"]),
                "ai_short_report": ai_assistance.get("short_report"),
                "ai_short_report_status": ai_assistance.get("short_report_status"),
                "ai_model": ai_assistance.get("model") if ai_assistance.get("status") == "AVAILABLE" else None,
            }
        ).execute()
        _insert_many("transactions", [{**row, "account_number": account_number} for row in transaction_rows])
        _insert_many(
            "daily_balances",
            [
                {"statement_id": statement_id, "balance_date": row["date"], "closing_balance": row["balance"]}
                for row in analysis["balances"].get("daily_balances", [])
            ],
        )
        _insert_many(
            "monthly_metrics",
            [
                {
                    "statement_id": statement_id,
                    "month": f'{item["month"]}-01',
                    "monthly_amb": item["amb"],
                    "days_observed": item["days_observed"],
                    "days_in_month": item["days_in_month"],
                    "is_partial_period": item["is_partial_period"],
                }
                for item in analysis["balances"].get("monthly_amb", [])
            ],
        )
        _insert_many(
            "income_sources",
            [
                {
                    "statement_id": statement_id,
                    "source_type": source["source_type"],
                    "description_key": source["description_key"],
                    "average_amount": source["average_amount"],
                    "confidence": source["consistency_ratio"],
                    "evidence": source,
                }
                for source in analysis["income"]["recurring_sources"]
            ],
        )
        _insert_many(
            "loan_obligations",
            [
                {
                    "statement_id": statement_id,
                    "lender_name": item["lender_name"],
                    "estimated_monthly_emi": item["estimated_monthly_emi"],
                    "confidence": item["confidence"],
                    "status": "OBSERVED",
                    "evidence": item,
                }
                for item in analysis["emi"]["obligations"]
            ],
        )
        _insert_many("risk_flags", analysis["risks"])
        _insert_many(
            "low_balance_episodes",
            [
                {"statement_id": statement_id, "account_number": account_number, **episode}
                for episode in analysis["low_balance_episodes"]
            ],
        )
        _insert_many(
            "unusual_transactions",
            [
                {
                    "statement_id": statement_id,
                    "transaction_id": item["transaction_id"],
                    "severity": item["severity"],
                    "reason": item["reason"],
                    "confidence": item["confidence"],
                    "source": item["source"],
                }
                for item in ai_assistance.get("unusual_transactions", [])
            ],
        )
        supabase.table("credit_assessments").insert(
            {
                "statement_id": statement_id,
                "account_number": account_number,
                "status": credit_assessment["status"],
                "risk_tier": credit_assessment.get("risk_tier"),
                "score": credit_assessment.get("score"),
                "basis": credit_assessment.get("basis"),
                "factors": credit_assessment.get("factors", []),
                "ai_conclusion_status": credit_assessment["ai_conclusion"]["status"],
                "ai_conclusion_model": credit_assessment["ai_conclusion"].get("model"),
                "ai_conclusion_text": credit_assessment["ai_conclusion"].get("conclusion"),
                "ai_key_reasons": credit_assessment["ai_conclusion"].get("key_reasons", []),
                "warnings": credit_assessment.get("warnings", []),
            }
        ).execute()
        statement_count = (
            supabase.table("bank_statements").select("id", count="exact").eq("account_number", account_number).execute()
        )
        supabase.table("accounts").update(
            {
                "last_statement_at": datetime.now(timezone.utc).isoformat(),
                "total_statements": statement_count.count or 1,
                "latest_risk_tier": credit_assessment.get("risk_tier"),
                "latest_credit_score": credit_assessment.get("score"),
            }
        ).eq("account_number", account_number).execute()
    except APIError as exc:
        logger.exception("Failed to persist statement %s for account %s", statement_id, account_number)
        raise HTTPException(status_code=502, detail="Analysis succeeded but saving it to the database failed") from exc


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).resolve().parents[2] / "frontend" / "index.html")


@app.get("/admin", include_in_schema=False)
def admin_console():
    return FileResponse(Path(__file__).resolve().parents[2] / "frontend" / "admin.html")


@app.post("/api/v1/analyze")
async def analyze_uploaded_statement(account_number: str = Form(...), file: UploadFile = File(...)):
    account_number = _normalize_account_number(account_number)
    filename = file.filename or ""
    content = await file.read(settings.max_upload_bytes + 1)
    _validate_upload(filename, file.content_type or "application/octet-stream", content)
    try:
        pages = extract_document(filename, content)
        transactions = parse_statement(filename, content, pages)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not transactions:
        raise HTTPException(
            status_code=422,
            detail="No transactions found. Include date, narration, and debit/credit or amount columns.",
        )

    statement_id = str(uuid4())
    transaction_rows = [
        {"id": str(uuid4()), "statement_id": statement_id, **row}
        for row in transactions
    ]
    gemini = GeminiService()
    ai_assistance = {
        "status": "UNAVAILABLE",
        "model": settings.gemini_model,
        "classification_status": "SKIPPED",
        "classification_count": 0,
        "unique_narrations_classified": 0,
        "average_balance_estimate": None,
        "average_balance_estimate_status": "SKIPPED",
        "unusual_transactions": [],
        "unusual_transactions_status": "SKIPPED",
        "short_report": None,
        "short_report_status": "SKIPPED",
        "report_is_verified_fact": False,
    }
    if gemini.configured():
        ai_assistance["status"] = "AVAILABLE"
        unique_descriptions = list(dict.fromkeys(row["description"] for row in transaction_rows))
        classifications = await gemini.classify(unique_descriptions)
        if classifications is not None:
            classified_at = datetime.now(timezone.utc).isoformat()
            classification_by_description = {
                unique_descriptions[item.index]: item for item in classifications
            }
            for row in transaction_rows:
                item = classification_by_description[row["description"]]
                row["category"] = item.category
                row["counterparty"] = item.counterparty
                row["classification_confidence"] = item.confidence
                row["classification_source"] = "GEMINI"
                row["classification_model"] = settings.gemini_model
                row["classification_at"] = classified_at
            ai_assistance["classification_count"] = len(classifications)
            ai_assistance["unique_narrations_classified"] = len(unique_descriptions)
            ai_assistance["classification_status"] = "COMPLETED"
        else:
            ai_assistance["classification_status"] = "FAILED"

    analysis = await _build_analysis(statement_id, transaction_rows)
    monthly_income = analysis["income"].get("recurring_monthly_income")
    foir = calculate_foir(
        monthly_income,
        analysis["emi"].get("estimated_monthly_emi") or "0",
    )
    credits = sum((Decimal(row["credit"]) for row in transaction_rows), Decimal(0))
    debits = sum((Decimal(row["debit"]) for row in transaction_rows), Decimal(0))

    credit_assessment = assess_creditworthiness(
        analysis["balances"], analysis["income"], foir, analysis["risks"], len(transaction_rows)
    )
    ai_conclusion = {"status": "NOT_CONFIGURED", "model": settings.gemini_model, "conclusion": None, "key_reasons": []}
    if credit_assessment["status"] == "ASSESSED":
        if gemini.configured():
            result = await gemini.assess_trustworthiness(credit_assessment)
            if result is not None:
                ai_conclusion = {
                    "status": "COMPLETED",
                    "model": settings.gemini_model,
                    "conclusion": result.conclusion,
                    "key_reasons": result.key_reasons,
                }
            else:
                ai_conclusion["status"] = "FAILED"
    credit_assessment["ai_conclusion"] = ai_conclusion

    if ai_assistance["status"] == "AVAILABLE":
        daily_balances = analysis["balances"].get("daily_balances", [])
        if daily_balances:
            average_balance_estimate = await gemini.calculate_average_balance(daily_balances)
            if average_balance_estimate is not None:
                ai_assistance["average_balance_estimate"] = average_balance_estimate
                ai_assistance["average_balance_estimate_status"] = "COMPLETED"
            else:
                ai_assistance["average_balance_estimate_status"] = "FAILED"
        unusual_transactions = await gemini.detect_unusual_transactions(
            [
                {
                    "index": index,
                    "date": row["transaction_date"],
                    "description": row["description"],
                    "debit": row["debit"],
                    "credit": row["credit"],
                    "closing_balance": row.get("closing_balance"),
                }
                for index, row in enumerate(transaction_rows)
            ],
            {"total_credits": str(credits), "total_debits": str(debits), "transaction_count": len(transaction_rows)},
        )
        if unusual_transactions is not None:
            ai_assistance["unusual_transactions"] = [
                {
                    "transaction_id": transaction_rows[item.index]["id"],
                    "transaction_date": transaction_rows[item.index]["transaction_date"],
                    "description": transaction_rows[item.index]["description"],
                    "debit": transaction_rows[item.index]["debit"],
                    "credit": transaction_rows[item.index]["credit"],
                    "severity": item.severity,
                    "reason": item.reason,
                    "confidence": item.confidence,
                    "source": "GEMINI_AI_ADVISORY",
                }
                for item in unusual_transactions
            ]
            ai_assistance["unusual_transactions_status"] = "COMPLETED"
        else:
            ai_assistance["unusual_transactions_status"] = "FAILED"
        short_report = await gemini.explain(
            {
                "statement_metrics_calculated_by_backend": {
                    "total_credits": str(credits),
                    "total_debits": str(debits),
                    "average_monthly_balance": analysis["balances"]["overall_average_balance"],
                    "balance_data_status": analysis["balances"]["status"],
                    "estimated_recurring_income": monthly_income,
                    "observed_monthly_emi": analysis["emi"]["estimated_monthly_emi"],
                    "observed_foir_percent": foir["observed_foir_percent"],
                    "low_balance_days": analysis["balances"]["days_below_threshold"],
                },
                "ai_average_balance_estimate": ai_assistance["average_balance_estimate"],
                "ai_average_balance_estimate_days": len(daily_balances),
                "data_quality_warnings": [
                    *analysis["balances"]["warnings"],
                    *analysis["income"]["warnings"],
                    *analysis["emi"]["warnings"],
                ],
                "rule_detected_risk_flags": [
                    {
                        "flag_type": flag["flag_type"],
                        "severity": flag["severity"],
                        "amount": flag["amount"],
                        "detection_date": flag["detection_date"],
                        "detection_rule": flag["detection_rule"],
                    }
                    for flag in analysis["risks"]
                ],
                "ai_flagged_unusual_transaction_count": len(ai_assistance["unusual_transactions"]),
                "instructions": (
                    "Write a short report from these values. Repeat figures exactly; do not "
                    "calculate them. If an AI average balance estimate is supplied, label it "
                    "as an unverified AI estimate."
                ),
            }
        )
        if short_report:
            ai_assistance["short_report"] = short_report
            ai_assistance["short_report_status"] = "COMPLETED"
        else:
            ai_assistance["short_report_status"] = "FAILED"

    _persist_statement(account_number, statement_id, filename, transaction_rows, analysis, foir, credit_assessment, ai_assistance)

    return {
        "statement_id": statement_id,
        "account_number": account_number,
        "filename": filename,
        "transaction_count": len(transaction_rows),
        "summary": {
            "total_credits": str(credits),
            "total_debits": str(debits),
            "average_monthly_balance": analysis["balances"]["overall_average_balance"],
            "balance_status": analysis["balances"]["status"],
            "recurring_monthly_income": monthly_income,
            "observed_monthly_emi": analysis["emi"]["estimated_monthly_emi"],
            "observed_foir_percent": foir["observed_foir_percent"],
            "risk_flag_count": len(analysis["risks"]),
            "low_balance_episode_count": len(analysis["low_balance_episodes"]),
            "ai_unusual_transaction_count": len(ai_assistance["unusual_transactions"]),
            "risk_tier": credit_assessment["risk_tier"],
        },
        "analysis": analysis,
        "foir": foir,
        "credit_assessment": credit_assessment,
        "ai_assistance": ai_assistance,
        "verified_details": {
            "average_monthly_balance": analysis["balances"]["overall_average_balance"],
            "balance_data_status": analysis["balances"]["status"],
            "foir": foir,
            "risk_flags": analysis["risks"],
            "low_balance_episodes": analysis["low_balance_episodes"],
        },
        "warnings": [
            *analysis["balances"]["warnings"],
            *analysis["income"]["warnings"],
            *analysis["emi"]["warnings"],
            f"Saved under account {account_number}. Upload again with the same account number to add another statement.",
        ],
        "transactions": transaction_rows,
    }


@app.get("/api/v1/accounts")
def list_accounts(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    result = (
        get_supabase().table("accounts").select("*", count="exact")
        .order("last_statement_at", desc=True)
        .range((page - 1) * page_size, page * page_size - 1)
        .execute()
    )
    return {"items": result.data or [], "page": page, "page_size": page_size, "total": result.count}


@app.get("/api/v1/accounts/{account_number}")
def get_account(account_number: str):
    account_number = _normalize_account_number(account_number)
    account = get_account_or_404(account_number)
    statements = (
        get_supabase().table("bank_statements").select("*")
        .eq("account_number", account_number)
        .order("uploaded_at", desc=True)
        .execute()
    )
    return {"account": account, "statements": statements.data or []}


@app.get("/api/v1/statements/{statement_id}")
def get_statement_detail(statement_id: str):
    statement = get_statement_or_404(statement_id)
    supabase = get_supabase()

    def rows(table: str, order: str | None = None) -> list[dict]:
        query = supabase.table(table).select("*").eq("statement_id", statement_id)
        if order:
            query = query.order(order)
        return query.execute().data or []

    credit_assessment = (
        supabase.table("credit_assessments").select("*").eq("statement_id", statement_id).maybe_single().execute()
    )
    return {
        "statement": statement,
        "transactions": rows("transactions", "transaction_date"),
        "risk_flags": rows("risk_flags"),
        "unusual_transactions": rows("unusual_transactions"),
        "income_sources": rows("income_sources"),
        "loan_obligations": rows("loan_obligations"),
        "daily_balances": rows("daily_balances", "balance_date"),
        "monthly_metrics": rows("monthly_metrics", "month"),
        "low_balance_episodes": rows("low_balance_episodes", "start_date"),
        "credit_assessment": credit_assessment.data,
    }
