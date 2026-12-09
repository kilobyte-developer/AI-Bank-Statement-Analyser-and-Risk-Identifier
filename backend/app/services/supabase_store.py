from functools import lru_cache
from typing import Any

from fastapi import HTTPException

from app.core.config import get_settings


@lru_cache
def get_supabase():
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail="Supabase database and storage are not configured")
    from supabase import create_client

    return create_client(settings.supabase_url, settings.supabase_service_role_key)


def statement_for_user(statement_id: str, user_id: str) -> dict[str, Any]:
    result = (
        get_supabase()
        .table("bank_statements")
        .select("*")
        .eq("id", statement_id)
        .eq("user_id", user_id)
        .maybe_single()
        .execute()
    )
    if not result.data:
        raise HTTPException(status_code=404, detail="Statement not found")
    return result.data


def get_transactions(statement_id: str) -> list[dict[str, Any]]:
    result = (
        get_supabase()
        .table("transactions")
        .select("*")
        .eq("statement_id", statement_id)
        .order("transaction_date")
        .order("created_at")
        .execute()
    )
    return result.data or []
