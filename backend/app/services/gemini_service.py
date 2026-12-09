import asyncio
import json
import logging
from decimal import Decimal
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.core.config import get_settings

logger = logging.getLogger(__name__)

Category = Literal[
    "INCOME",
    "FOOD",
    "TRANSPORT",
    "UTILITIES",
    "SHOPPING",
    "HEALTH",
    "LOAN_REPAYMENT",
    "TRANSFER",
    "CASH",
    "OTHER",
    "UNKNOWN",
]
Severity = Literal["LOW", "MEDIUM", "HIGH"]
RiskTier = Literal["LOW", "MEDIUM", "HIGH"]

_CATEGORY_VALUES = ["INCOME", "FOOD", "TRANSPORT", "UTILITIES", "SHOPPING", "HEALTH", "LOAN_REPAYMENT", "TRANSFER", "CASH", "OTHER", "UNKNOWN"]

_CLASSIFICATION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classifications": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "index": {"type": "INTEGER"},
                    "category": {"type": "STRING", "enum": _CATEGORY_VALUES},
                    "counterparty": {"type": "STRING", "nullable": True},
                    "confidence": {"type": "NUMBER"},
                },
                "required": ["index", "category", "confidence"],
            },
        }
    },
    "required": ["classifications"],
}
_UNUSUAL_TRANSACTION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "unusual_transactions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "index": {"type": "INTEGER"},
                    "severity": {"type": "STRING", "enum": ["LOW", "MEDIUM", "HIGH"]},
                    "reason": {"type": "STRING"},
                    "confidence": {"type": "NUMBER"},
                },
                "required": ["index", "severity", "reason", "confidence"],
            },
        }
    },
    "required": ["unusual_transactions"],
}
_EXPLANATION_SCHEMA = {"type": "OBJECT", "properties": {"summary": {"type": "STRING"}}, "required": ["summary"]}
_AVERAGE_BALANCE_SCHEMA = {
    "type": "OBJECT",
    "properties": {"average_balance": {"type": "NUMBER", "nullable": True}},
    "required": ["average_balance"],
}
_TRUST_CONCLUSION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "risk_tier": {"type": "STRING", "enum": ["LOW", "MEDIUM", "HIGH"]},
        "conclusion": {"type": "STRING"},
        "key_reasons": {"type": "ARRAY", "items": {"type": "STRING"}, "maxItems": 4},
    },
    "required": ["risk_tier", "conclusion", "key_reasons"],
}

_CLASSIFY_PROMPT = (
    "Classify each bank narration using only its supplied text. Never infer "
    "amounts, dates, balances, or unsupported facts. Return JSON with a "
    "classifications array; each item has index, category, counterparty, "
    "confidence. Allowed categories: INCOME, FOOD, TRANSPORT, UTILITIES, "
    "SHOPPING, HEALTH, LOAN_REPAYMENT, TRANSFER, CASH, OTHER, UNKNOWN."
)
_UNUSUAL_TRANSACTION_PROMPT = (
    "Review each supplied bank transaction for anything unusual that a human "
    "reviewer should look at: for example an amount that is unusually large next "
    "to the others, a suspicious or inconsistent narration, round-figure cash "
    "activity, or odd timing. This is a supplementary, advisory pass; a separate "
    "rule-based system already produces this statement's verified risk flags, so "
    "only surface transactions that are genuinely noteworthy and skip anything "
    "ordinary. Reference transactions only by the index supplied with them; never "
    "invent a transaction, amount, or date, and never use any index absent from the "
    "supplied list. Do not allege fraud and do not make a lending decision; call "
    "anything you find an observation, not proof of wrongdoing. An empty list is a "
    "valid answer. Return JSON with an unusual_transactions array; each item has "
    "index, severity (LOW, MEDIUM, or HIGH), reason (one short sentence), and "
    "confidence (0 to 1)."
)
_EXPLAIN_PROMPT = (
    "Return JSON with one string field named summary. Write a short statement report "
    "of at most 100 words using only the supplied facts. Include the supplied average "
    "balance and balance-data status; include FOIR only if a numeric FOIR was supplied; "
    "mention the supplied risk flag types and severities when present, and mention the "
    "supplied count of separately AI-flagged unusual transactions when it is greater than "
    "zero. If a value is null, say it is unavailable. Do not calculate or alter any "
    "numbers, invent facts, make lending decisions, or allege fraud. Call risk flags and "
    "unusual transactions observations, not proof of wrongdoing."
)
_AVERAGE_BALANCE_PROMPT = (
    "Calculate the arithmetic mean of the supplied observed daily closing "
    "balances. Use every supplied balance exactly once; do not infer missing "
    "days, use transaction amounts, or round the result. Return JSON with one "
    "field, average_balance, containing the result as a number or null."
)
_TRUST_CONCLUSION_PROMPT = (
    "You write the narrative portion of a bank-statement credit-risk report. A separate "
    "rule-based system has already computed the risk_tier and the factors behind it from "
    "this statement's verified figures; you do not calculate or alter either one. Restate "
    "the exact risk_tier you were given in the input back into your risk_tier field, "
    "unchanged. Write conclusion as 2-3 plain-language sentences, for a human loan "
    "reviewer, summarizing whether this statement's evidence leans toward lower or higher "
    "credit risk, using only the supplied factors. Never say a loan is approved, denied, "
    "or should be granted, and never allege fraud; call this evidence for a human "
    "reviewer's decision, not a decision itself. List key_reasons as up to 4 short phrases "
    "drawn only from the supplied factors. Do not invent numbers, facts, or additional "
    "risk factors beyond what is supplied."
)


class Classification(BaseModel):
    index: int = Field(ge=0)
    category: Category
    counterparty: str | None = None
    confidence: float = Field(ge=0, le=1)


class ClassificationBatch(BaseModel):
    classifications: list[Classification]


class UnusualTransactionFlag(BaseModel):
    index: int = Field(ge=0)
    severity: Severity
    reason: str = Field(min_length=1, max_length=400)
    confidence: float = Field(ge=0, le=1)


class UnusualTransactionBatch(BaseModel):
    unusual_transactions: list[UnusualTransactionFlag] = Field(default_factory=list)


class ExplanationResponse(BaseModel):
    summary: str = Field(min_length=1)


class AverageBalanceResponse(BaseModel):
    average_balance: Decimal | None

    @field_validator("average_balance")
    @classmethod
    def average_balance_must_be_finite(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and not value.is_finite():
            raise ValueError("Average balance must be finite")
        return value


class TrustConclusion(BaseModel):
    risk_tier: RiskTier
    conclusion: str = Field(min_length=1, max_length=800)
    key_reasons: list[str] = Field(default_factory=list, max_length=4)


class GeminiService:
    """The only place in this codebase that talks to an LLM. Every call is
    best-effort (two retries, then a typed `None`/failure status) and
    advisory-only — no number or verdict this app relies on comes from here."""

    def __init__(self):
        settings = get_settings()
        self.api_key = settings.gemini_api_key
        self.model = settings.gemini_model
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"

    def configured(self) -> bool:
        return bool(self.api_key)

    async def _call(self, system_prompt: str, contents: dict, response_schema: dict, timeout: float = 60) -> dict:
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": json.dumps(contents)}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": response_schema,
            },
        }
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        url = f"{self.base_url}/models/{self.model}:generateContent"
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)

    async def classify(self, descriptions: list[str]) -> list[Classification] | None:
        if not self.configured():
            return None
        results = []
        for start in range(0, len(descriptions), 20):
            batch = await self._classify_batch(descriptions[start:start + 20])
            if batch is None:
                return None
            results.extend(
                Classification(index=item.index + start, category=item.category, counterparty=item.counterparty, confidence=item.confidence)
                for item in batch
            )
        return results

    async def _classify_batch(self, descriptions: list[str]) -> list[Classification] | None:
        if not descriptions:
            return []
        for attempt in range(2):
            try:
                raw = await self._call(_CLASSIFY_PROMPT, {"descriptions": descriptions}, _CLASSIFICATION_SCHEMA)
                result = ClassificationBatch.model_validate(raw).classifications
                if sorted(item.index for item in result) != list(range(len(descriptions))):
                    raise ValueError("Gemini returned missing or duplicate classification indexes")
                return result
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError, ValidationError) as exc:
                logger.warning("Gemini classification attempt %s failed: %s", attempt + 1, type(exc).__name__)
                if attempt == 0:
                    await asyncio.sleep(0.25)
        return None

    async def detect_unusual_transactions(
        self, transactions: list[dict], statement_totals: dict | None = None
    ) -> list[UnusualTransactionFlag] | None:
        if not self.configured():
            return None
        results = []
        for start in range(0, len(transactions), 25):
            chunk = transactions[start:start + 25]
            local_chunk = [{**row, "index": local_index} for local_index, row in enumerate(chunk)]
            batch = await self._detect_unusual_batch(local_chunk, statement_totals)
            if batch is None:
                return None
            results.extend(
                UnusualTransactionFlag(index=item.index + start, severity=item.severity, reason=item.reason, confidence=item.confidence)
                for item in batch
            )
        return results

    async def _detect_unusual_batch(
        self, transactions: list[dict], statement_totals: dict | None
    ) -> list[UnusualTransactionFlag] | None:
        if not transactions:
            return []
        contents = {"transactions": transactions}
        if statement_totals:
            contents["statement_totals_for_context"] = statement_totals
        for attempt in range(2):
            try:
                raw = await self._call(_UNUSUAL_TRANSACTION_PROMPT, contents, _UNUSUAL_TRANSACTION_SCHEMA)
                result = UnusualTransactionBatch.model_validate(raw).unusual_transactions
                if any(item.index >= len(transactions) for item in result):
                    raise ValueError("Gemini referenced a transaction index outside the supplied batch")
                return result
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError, ValidationError) as exc:
                logger.warning("Gemini unusual-transaction detection attempt %s failed: %s", attempt + 1, type(exc).__name__)
                if attempt == 0:
                    await asyncio.sleep(0.25)
        return None

    async def explain(self, report_facts: dict) -> str | None:
        if not self.configured():
            return None
        for attempt in range(2):
            try:
                raw = await self._call(_EXPLAIN_PROMPT, report_facts, _EXPLANATION_SCHEMA)
                return ExplanationResponse.model_validate(raw).summary.strip()
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError, ValidationError) as exc:
                logger.warning("Gemini report explanation attempt %s failed: %s", attempt + 1, type(exc).__name__)
                if attempt == 0:
                    await asyncio.sleep(0.25)
        return None

    async def calculate_average_balance(self, daily_balances: list[dict]) -> str | None:
        if not self.configured() or not daily_balances:
            return None
        for attempt in range(2):
            try:
                raw = await self._call(_AVERAGE_BALANCE_PROMPT, {"daily_balances": daily_balances}, _AVERAGE_BALANCE_SCHEMA)
                result = AverageBalanceResponse.model_validate(raw)
                return str(result.average_balance) if result.average_balance is not None else None
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError, ValidationError) as exc:
                logger.warning("Gemini average balance attempt %s failed: %s", attempt + 1, type(exc).__name__)
                if attempt == 0:
                    await asyncio.sleep(0.25)
        return None

    async def assess_trustworthiness(self, trust_assessment: dict) -> TrustConclusion | None:
        if not self.configured():
            return None
        expected_tier = trust_assessment.get("risk_tier")
        for attempt in range(2):
            try:
                raw = await self._call(_TRUST_CONCLUSION_PROMPT, {"rule_based_assessment": trust_assessment}, _TRUST_CONCLUSION_SCHEMA, timeout=30)
                result = TrustConclusion.model_validate(raw)
                if result.risk_tier != expected_tier:
                    raise ValueError("Gemini returned a risk_tier that did not match the supplied assessment")
                return result
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError, ValidationError) as exc:
                logger.warning("Gemini trust-assessment attempt %s failed: %s", attempt + 1, type(exc).__name__)
                if attempt == 0:
                    await asyncio.sleep(0.25)
        return None
