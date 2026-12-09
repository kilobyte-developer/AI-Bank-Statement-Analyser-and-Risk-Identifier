# Bank Statement Analyzer — Documentation

A FastAPI backend + two static HTML pages that turn a bank statement
(CSV/XLSX/PDF) into a full financial breakdown and a rule-based credit-risk
score, stored per bank account number in Supabase. One optional cloud LLM
(Gemini 2.5 Flash) adds advisory narrative on top — it never computes a
number or decides the risk tier.

> **No login anywhere.** The bank account number is the only identifier.
> This is a deliberate choice for a learning/practice project — see
> [Limitations](#limitations) before using this for anything real.

## Screenshots

**Overview tab** — account metrics, normal credit/debit ranges, and the
rule-based credit-risk tier, all computed without an LLM:

![Overview tab: totals, normal ranges, and a HIGH credit-risk tier](docs/screenshots/overview-tab.png)

**Risk flags tab** — rule-based flags (e.g. `NEGATIVE_BALANCE`) shown with
their evidence, alongside the Gemini classification count:

![Risk flags tab showing a NEGATIVE_BALANCE flag with evidence](docs/screenshots/risk-flags-tab.png)

**Gemini API usage** (Google AI Studio) — the optional AI features run on
the free tier; this project's real usage during testing:

![Gemini API usage dashboard: input/output tokens and request count](docs/screenshots/gemini-api-usage.png)

## 1. What it does

| Feature | How |
| --- | --- |
| Transaction extraction | CSV, XLSX, PDF (text-layer), JPG/PNG (needs optional OCR) |
| Balance analysis | Daily/monthly average balance, reconciliation, data-quality status |
| Low-balance detection | Counts distinct **episodes** below ₹1000 (configurable), not raw days |
| Recurring income | Detected by narration pattern + ≥2 occurrences, ±15% amount, ~monthly spacing |
| EMI / loan detection | Same recurring-pattern logic applied to loan-shaped debits |
| FOIR | Existing (+ optional proposed) EMI ÷ recurring income |
| Risk flags | Returned payments, sudden deposits/withdrawals, cash patterns, rapid money movement, negative balance, low-balance streaks — each with evidence |
| Credit-risk score | Rule-based `LOW`/`MEDIUM`/`HIGH` tier (0-100 score) from the signals above — never an LLM |
| AI narrative (optional) | Gemini 2.5 Flash: category suggestions, an independent unusual-transaction pass, a short report, and a plain-language write-up of the credit-risk tier |
| Storage | Every statement, transaction, flag, episode, and credit score is saved to Supabase, keyed by account number |
| Admin console | Browse every account/statement/score at `/admin`, no login |

Every number above (including the credit-risk tier) is computed by
deterministic Python — see `backend/app/engines/`. Gemini only narrates
what's already been computed; disconnect it and everything above still
works, minus the narrative text.

## 2. Quick start

```powershell
# 1. Create a Supabase project, then run this once in its SQL editor:
#    backend/database/migrations/202612090001_multi_user_schema.sql

# 2. Set up the backend
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
copy backend\.env.example backend\.env
#    then fill in SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in backend\.env

# 3. Run it
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001
```

Open **http://127.0.0.1:8001** (analyzer) and **http://127.0.0.1:8001/admin**
(admin console). Full step-by-step instructions, including the optional
Gemini key, are in [EXECUTION.md](EXECUTION.md).

## 3. API reference

| Method & path | Body / params | Returns |
| --- | --- | --- |
| `GET /health` | — | `{"status": "ok"}` |
| `POST /api/v1/analyze` | form: `account_number`, `file` | Full analysis (summary, risk flags, low-balance episodes, credit assessment, transactions) — persisted to Supabase |
| `GET /api/v1/accounts` | query: `page`, `page_size` | Every account, with cached latest risk tier/score |
| `GET /api/v1/accounts/{account_number}` | — | One account's profile + every statement it has uploaded |
| `GET /api/v1/statements/{statement_id}` | — | One statement's full breakdown: transactions, risk flags, unusual transactions, income sources, loan obligations, daily balances, monthly metrics, low-balance episodes, credit assessment |

`account_number` must be 4-34 letters/digits. There is no authentication
on any of these routes.

## 4. Database schema

One migration: [`backend/database/migrations/202612090001_multi_user_schema.sql`](backend/database/migrations/202612090001_multi_user_schema.sql).

| Table | Purpose |
| --- | --- |
| `accounts` | One row per bank account number; caches `latest_risk_tier`/`latest_credit_score`/`total_statements` |
| `bank_statements` | One row per upload: totals, FOIR, balance status, risk/episode counts, AI short report |
| `transactions` | Every parsed transaction, with classification fields |
| `daily_balances` / `monthly_metrics` | The balance engine's per-day and per-month figures |
| `income_sources` / `loan_obligations` | Recurring income / EMI evidence |
| `risk_flags` | Rule-based flags, with evidence and detection rule |
| `unusual_transactions` | Gemini's advisory flags (separate from `risk_flags`, never merged) |
| `low_balance_episodes` | One row per distinct dip below the threshold |
| `credit_assessments` | One row per statement: risk tier, score, factors, Gemini's conclusion |

No RLS, no Supabase Auth — the backend connects as `service_role` only.

## 5. Configuration

All in `backend/.env` (see `backend/.env.example`):

| Variable | Required? | Purpose |
| --- | --- | --- |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | Yes | Every upload is persisted — no in-memory fallback |
| `GEMINI_API_KEY` | No | Enables all AI narrative features; omit to run fully rule-based |
| `GEMINI_MODEL` | No (default `gemini-2.5-flash`) | Model for every Gemini call |
| `LOW_BALANCE_THRESHOLD` | No (default `1000`) | ₹ threshold for low-balance days/episodes |
| `RISK_SUDDEN_MULTIPLIER` / `RISK_SUDDEN_MINIMUM` | No (default `5` / `10000`) | Sudden-deposit/withdrawal thresholds |
| `MAX_UPLOAD_BYTES` | No (default 20 MB) | Upload size ceiling |
| `ALLOWED_ORIGINS` | No | CORS allow-list |

## 6. Project layout

```
backend/
  app/
    main.py                 FastAPI app: validation, the upload endpoint,
                             account/statement read endpoints
    core/config.py           All settings
    engines/                 Pure, testable financial logic (no I/O, no LLM)
    services/
      document_extractor.py  File → raw text/rows (PDF, XLSX, CSV, OCR)
      transaction_parser.py  Raw text/rows → structured transactions
      gemini_service.py      The only code that calls an LLM
      supabase_store.py      Supabase client + 404-or-return helpers
  database/migrations/        One SQL file, the current schema
  tests/                      42 tests, no live Supabase/Gemini needed
frontend/
  index.html                 The analyzer (upload + results)
  admin.html                 The admin console
```

## 7. Testing

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest
```

42 tests. `GeminiService` is monkeypatched to fakes; Supabase is replaced
by a small in-memory double in `tests/test_api.py` — no network access or
live credentials needed.

## 8. Limitations

- **No access control.** Anyone who knows (or guesses) an account number
  can view or add to its data; the admin console has no gate at all.
  Accepted trade-off for a learning project — never deploy this where
  untrusted people can reach it.
- **Not a lending decision.** The credit-risk tier is evidence for a
  human reviewer, not an approve/deny verdict, and is never produced by
  an LLM.
- **Not a fraud detector.** Risk flags and Gemini's observations are
  flagged items for review, not proof of wrongdoing.
- **Not transactional.** A failure partway through saving a statement can
  leave it partially persisted (no multi-statement DB transaction).
- **One statement = one account's continuous history.** No
  multi-account files.

For the full design rationale, see [ARCHITECTURE.md](ARCHITECTURE.md).
For a guided first run, see [EXECUTION.md](EXECUTION.md).
