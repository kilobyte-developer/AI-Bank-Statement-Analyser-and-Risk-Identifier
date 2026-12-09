from functools import lru_cache
from typing import Any

from fastapi import HTTPException

from app.core.config import get_settings


@lru_cache
def get_supabase():
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail="Supabase database is not configured")
    from supabase import create_client

    return create_client(settings.supabase_url, settings.supabase_service_role_key)


def get_account_or_404(account_number: str) -> dict[str, Any]:
    result = get_supabase().table("accounts").select("*").eq("account_number", account_number).maybe_single().execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="No account found for this account number")
    return result.data


def get_statement_or_404(statement_id: str) -> dict[str, Any]:
    result = get_supabase().table("bank_statements").select("*").eq("id", statement_id).maybe_single().execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="Statement not found")
    return result.data
