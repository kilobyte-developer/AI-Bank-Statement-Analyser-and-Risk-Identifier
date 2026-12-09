import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from statistics import median, quantiles
from uuid import uuid4

from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import httpx
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field, field_validator
from storage3.exceptions import StorageException

from app.core.config import get_settings
from app.core.security import AuthenticatedUser, require_user
from app.engines.balance_engine import calculate_balances
from app.engines.emi_engine import detect_emis
from app.engines.foir_engine import calculate_foir
from app.engines.income_engine import analyze_income
from app.engines.risk_engine import detect_risks
from app.engines.trust_engine import assess_creditworthiness
from app.services.document_extractor import extract_document
from app.services.gemini_service import GeminiService
from app.services.supabase_store import get_supabase, get_transactions, statement_for_user
from app.services.transaction_parser import parse_statement

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()
app = FastAPI(title="AI Bank Statement Analyzer", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.allowed_origins.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


class FoirRequest(BaseModel):
    proposed_emi: Decimal = Field(default=Decimal(0), ge=0)


class CategoryCorrection(BaseModel):
    category: str = Field(min_length=1, max_length=60)
    subcategory: str | None = Field(default=None, max_length=80)

    @field_validator("category")
    @classmethod
    def category_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Category must contain non-whitespace characters")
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
    balance = calculate_balances(transactions, Decimal(str(settings.low_balance_threshold)))
    income = analyze_income(transactions)
    emi = detect_emis(transactions)
    risks = detect_risks(
        statement_id,
        transactions,
        balance.get("daily_balances"),
        Decimal(str(settings.low_balance_threshold)),
        settings.risk_sudden_multiplier,
        settings.risk_sudden_minimum,
    )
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
    }


def _insert_many(table: str, rows: list[dict]) -> None:
    if rows:
        get_supabase().table(table).insert(rows).execute()


async def _persist_analysis(statement_id: str, filename: str, transactions: list[dict], analysis: dict) -> None:
    supabase = get_supabase()
    recurring_ids = {
        transaction_id
        for source in analysis["income"]["recurring_sources"]
        for transaction_id in source["transaction_ids"]
    }
    recurring_ids.update(
        transaction_id
        for obligation in analysis["emi"]["obligations"]
        for transaction_id in obligation["transaction_ids"]
    )
    if recurring_ids:
        supabase.table("transactions").update({"is_recurring_candidate": True}).eq(
            "statement_id", statement_id
        ).in_("id", list(recurring_ids)).execute()
    _insert_many(
        "daily_balances",
        [
            {"statement_id": statement_id, "balance_date": row["date"], "closing_balance": row["balance"]}
            for row in analysis["balances"]["daily_balances"]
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
    cashflow_by_month = {item["month"]: item for item in analysis["monthly_cashflow"]}
    monthly_rows = []
    for item in analysis["balances"]["monthly_amb"]:
        monthly_rows.append({
            "statement_id": statement_id,
            "month": f'{item["month"]}-01',
            "monthly_amb": item["amb"],
            "metrics": {
                "days_observed": item["days_observed"],
                "days_in_month": item["days_in_month"],
                "is_partial_period": item["is_partial_period"],
                **cashflow_by_month.get(item["month"], {}),
            },
        })
    _insert_many("monthly_metrics", monthly_rows)
    observed_foir = calculate_foir(
        analysis["income"]["recurring_monthly_income"],
        analysis["emi"]["estimated_monthly_emi"],
    )
    methods = sorted({row["extraction_method"] for row in transactions})
    report = {
        "statement_information": {"statement_id": statement_id, "original_filename": filename},
        "analysis_period": {
            "from": transactions[0]["transaction_date"],
            "to": transactions[-1]["transaction_date"],
        },
        "data_extraction_quality": {
            "transactions_extracted": len(transactions),
            "extraction_methods": methods,
            "unclassified_transactions": sum(row.get("category") == "UNKNOWN" for row in transactions),
            "transactions_with_unclassified_amount": sum(row.get("unclassified_amount") is not None for row in transactions),
            "balance_status": analysis["balances"]["status"],
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verified_calculations": {
            "balance": analysis["balances"],
            "income": {key: value for key, value in analysis["income"].items() if key != "classified_credits"},
            "emi": analysis["emi"],
            "monthly_credit_debit_summary": analysis["monthly_cashflow"],
            "observed_foir": observed_foir,
        },
        "detected_patterns": analysis["risks"],
        "data_quality_warnings": [
            *analysis["balances"]["warnings"],
            *analysis["income"]["warnings"],
            *analysis["emi"]["warnings"],
        ],
        "ai_interpretations": None,
        "unverified_observations": [
            "Observed loan obligations may not represent the user's complete debt exposure."
        ],
    }
    gemini = GeminiService()
    total_credits = sum((Decimal(str(row.get("credit") or 0)) for row in transactions), Decimal(0))
    total_debits = sum((Decimal(str(row.get("debit") or 0)) for row in transactions), Decimal(0))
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
            for index, row in enumerate(transactions)
        ],
        {"total_credits": str(total_credits), "total_debits": str(total_debits), "transaction_count": len(transactions)},
    )
    unusual_transaction_payload = [
        {
            "transaction_id": transactions[item.index]["id"],
            "transaction_date": transactions[item.index]["transaction_date"],
            "description": transactions[item.index]["description"],
            "debit": transactions[item.index]["debit"],
            "credit": transactions[item.index]["credit"],
            "severity": item.severity,
            "reason": item.reason,
            "confidence": item.confidence,
            "source": "GEMINI_AI_ADVISORY",
        }
        for item in (unusual_transactions or [])
    ]
    narrative = await gemini.explain(
        {
            "average_balance": analysis["balances"].get("overall_average_balance"),
            "monthly_income": analysis["income"].get("recurring_monthly_income"),
            "observed_monthly_emi": analysis["emi"].get("estimated_monthly_emi"),
            "risk_flags": [
                {
                    "flag_type": flag["flag_type"],
                    "severity": flag["severity"],
                    "description": flag["description"],
                    "evidence": flag["evidence"],
                }
                for flag in analysis["risks"]
            ],
            "ai_flagged_unusual_transaction_count": len(unusual_transaction_payload),
        }
    )
    if narrative or unusual_transactions is not None:
        report["ai_interpretations"] = {
            "summary": narrative,
            "unusual_transactions": unusual_transaction_payload,
            "unusual_transactions_verified_fact": False,
            "source": "Gemini",
            "verified_fact": False,
        }
    supabase.table("analysis_reports").insert(
        {"statement_id": statement_id, "report": report, "model_name": settings.gemini_model if narrative or unusual_transactions is not None else None}
    ).execute()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def public_config():
    return {
        "supabase_url": settings.supabase_url,
        "supabase_anon_key": settings.supabase_anon_key,
    }


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).resolve().parents[2] / "frontend" / "index.html")


@app.post("/api/v1/analyze")
async def analyze_uploaded_statement(file: UploadFile = File(...)):
    filename = file.filename or ""
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in {"csv", "xlsx", "pdf"}:
        raise HTTPException(status_code=415, detail="Choose a CSV, Excel (.xlsx), or PDF statement")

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

    return {
        "statement_id": statement_id,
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
        },
        "warnings": [
            *analysis["balances"]["warnings"],
            *analysis["income"]["warnings"],
            *analysis["emi"]["warnings"],
            "Results are based only on this statement. The uploaded file is not saved by this local upload flow.",
        ],
        "transactions": transaction_rows,
    }


@app.post("/api/v1/statements/upload", status_code=201)
async def upload_statement(
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(require_user),
):
    content = await file.read(settings.max_upload_bytes + 1)
    filename = file.filename or ""
    _validate_upload(filename, file.content_type or "application/octet-stream", content)
    statement_id = str(uuid4())
    object_path = f"{user.id}/{statement_id}/{filename.replace('/', '_').replace(chr(92), '_')}"
    supabase = get_supabase()
    supabase.table("bank_statements").insert(
        {
            "id": statement_id,
            "user_id": user.id,
            "original_filename": filename,
            "storage_path": object_path,
            "status": "PENDING",
        }
    ).execute()
    supabase.table("bank_statements").update({"status": "PROCESSING"}).eq("id", statement_id).eq("user_id", user.id).execute()
    try:
        supabase.storage.from_(settings.supabase_storage_bucket).upload(
            object_path,
            content,
            {"content-type": file.content_type or "application/octet-stream", "upsert": "false"},
        )
        pages = extract_document(filename, content)
        transactions = parse_statement(filename, content, pages)
        if not transactions:
            raise ValueError("No supported transaction rows could be extracted from this document")
        classifications = await GeminiService().classify([row["description"] for row in transactions])
        if classifications:
            classified_at = datetime.now(timezone.utc).isoformat()
            for result in classifications:
                row = transactions[result.index]
                row["category"] = result.category
                row["counterparty"] = result.counterparty
                row["classification_confidence"] = result.confidence
                row["classification_source"] = "GEMINI"
                row["classification_model"] = settings.gemini_model
                row["classification_at"] = classified_at
        transaction_rows = [
            {"id": str(uuid4()), "statement_id": statement_id, **row}
            for row in transactions
        ]
        _insert_many("statement_pages", [
            {"statement_id": statement_id, "page_number": page.page_number, "extracted_text": page.text, "extraction_method": page.method}
            for page in pages
        ])
        _insert_many("transactions", transaction_rows)
        analysis = await _build_analysis(statement_id, transaction_rows)
        await _persist_analysis(statement_id, filename, transaction_rows, analysis)
        supabase.table("bank_statements").update(
            {
                "status": "COMPLETED",
                "processed_at": datetime.now(timezone.utc).isoformat(),
                "transaction_count": len(transaction_rows),
                "analysis_period_start": transaction_rows[0]["transaction_date"],
                "analysis_period_end": transaction_rows[-1]["transaction_date"],
            }
        ).eq("id", statement_id).eq("user_id", user.id).execute()
    except (ValueError, RuntimeError) as exc:
        supabase.table("bank_statements").update(
            {"status": "FAILED", "error_message": str(exc)}
        ).eq("id", statement_id).eq("user_id", user.id).execute()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (StorageException, APIError, httpx.HTTPError) as exc:
        logger.exception("Statement processing failed for statement %s", statement_id)
        supabase.table("bank_statements").update(
            {"status": "FAILED", "error_message": "A storage or database operation failed"}
        ).eq("id", statement_id).eq("user_id", user.id).execute()
        raise HTTPException(status_code=502, detail="Statement processing could not be completed") from exc
    return {"statement_id": statement_id, "status": "COMPLETED", "transaction_count": len(transaction_rows)}


@app.get("/api/v1/statements")
def list_statements(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    user: AuthenticatedUser = Depends(require_user),
):
    result = (
        get_supabase().table("bank_statements").select("*", count="exact")
        .eq("user_id", user.id).order("created_at", desc=True)
        .range((page - 1) * page_size, page * page_size - 1).execute()
    )
    return {"items": result.data or [], "page": page, "page_size": page_size, "total": result.count}


@app.get("/api/v1/statements/{statement_id}")
def get_statement(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    return statement_for_user(statement_id, user.id)


@app.get("/api/v1/statements/{statement_id}/status")
def get_status(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    statement = statement_for_user(statement_id, user.id)
    return {"statement_id": statement_id, "status": statement["status"], "error_message": statement.get("error_message")}


@app.get("/api/v1/statements/{statement_id}/transactions")
def list_transactions(
    statement_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    start_date: date | None = None,
    end_date: date | None = None,
    transaction_type: str | None = Query(None, pattern="^(DEBIT|CREDIT|UNKNOWN)$"),
    category: str | None = None,
    min_confidence: float | None = Query(None, ge=0, le=1),
    search: str | None = Query(None, max_length=100),
    user: AuthenticatedUser = Depends(require_user),
):
    statement_for_user(statement_id, user.id)
    if start_date and end_date and end_date < start_date:
        raise HTTPException(status_code=422, detail="end_date must be on or after start_date")
    query = get_supabase().table("transactions").select("*", count="exact").eq("statement_id", statement_id)
    if start_date:
        query = query.gte("transaction_date", start_date)
    if end_date:
        query = query.lte("transaction_date", end_date)
    if transaction_type:
        query = query.eq("transaction_type", transaction_type)
    if category:
        query = query.eq("category", category)
    if min_confidence is not None:
        query = query.gte("classification_confidence", min_confidence)
    if search:
        query = query.ilike("description", f"%{search}%")
    result = query.order("transaction_date", desc=True).range((page - 1) * page_size, page * page_size - 1).execute()
    return {"items": result.data or [], "page": page, "page_size": page_size, "total": result.count}


@app.patch("/api/v1/statements/{statement_id}/transactions/{transaction_id}")
def correct_transaction_category(
    statement_id: str,
    transaction_id: str,
    body: CategoryCorrection,
    user: AuthenticatedUser = Depends(require_user),
):
    statement_for_user(statement_id, user.id)
    result = (
        get_supabase().table("transactions")
        .update(
            {
                "category": body.category.strip().upper(),
                "subcategory": body.subcategory.strip() if body.subcategory else None,
                "classification_source": "MANUAL",
                "classification_confidence": None,
                "classification_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        .eq("id", transaction_id)
        .eq("statement_id", statement_id)
        .select("*")
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return result.data[0]


@app.get("/api/v1/statements/{statement_id}/amb")
def get_amb(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    statement_for_user(statement_id, user.id)
    return calculate_balances(get_transactions(statement_id), Decimal(str(settings.low_balance_threshold)))


@app.get("/api/v1/statements/{statement_id}/income")
def get_income(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    statement_for_user(statement_id, user.id)
    return analyze_income(get_transactions(statement_id))


@app.get("/api/v1/statements/{statement_id}/emi")
def get_emi(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    statement_for_user(statement_id, user.id)
    return detect_emis(get_transactions(statement_id))


@app.post("/api/v1/statements/{statement_id}/foir")
def get_foir(statement_id: str, body: FoirRequest, user: AuthenticatedUser = Depends(require_user)):
    statement_for_user(statement_id, user.id)
    transactions = get_transactions(statement_id)
    income = analyze_income(transactions).get("recurring_monthly_income")
    emi = detect_emis(transactions).get("estimated_monthly_emi") or "0"
    try:
        return calculate_foir(income, emi, body.proposed_emi)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/v1/statements/{statement_id}/risk")
def get_risks(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    statement_for_user(statement_id, user.id)
    result = get_supabase().table("risk_flags").select("*").eq("statement_id", statement_id).order("created_at").execute()
    return {"items": result.data or []}


@app.get("/api/v1/statements/{statement_id}/report")
def get_report(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    statement_for_user(statement_id, user.id)
    result = get_supabase().table("analysis_reports").select("report,created_at").eq("statement_id", statement_id).order("created_at", desc=True).limit(1).execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="Analysis report is not available")
    return result.data[0]["report"]


@app.delete("/api/v1/statements/{statement_id}", status_code=204)
def delete_statement(statement_id: str, user: AuthenticatedUser = Depends(require_user)):
    statement = statement_for_user(statement_id, user.id)
    get_supabase().storage.from_(settings.supabase_storage_bucket).remove([statement["storage_path"]])
    get_supabase().table("bank_statements").delete().eq("id", statement_id).eq("user_id", user.id).execute()
