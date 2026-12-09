# Architecture

## 1. Problem statement

Lenders, credit-risk teams, and individuals need to turn a raw bank
statement (PDF, scanned image, CSV, or Excel) into decision-useful signals:
how much money moves in and out, what counts as a normal transaction size
for this account, what the account's recurring income and debt
obligations actually are, how often it has run low on balance, whether
anything in the statement looks risky enough to warrant a human's
attention, and — pulling all of that together — how much credit risk the
statement's evidence actually points to. This project does that with a
**two-layer design**: a deterministic, auditable financial engine
(balance, income, EMI, FOIR, low-balance episodes, risk flags, and a
rule-based credit-risk tier — see §5's trust engine) that does every
calculation and every risk determination, plus one optional cloud LLM
integration (Gemini 2.5 Flash) that adds advisory narrative, suggested
categories, and a supplementary pass for unusual transactions — and is
never the source of a number or a verdict the app relies on.

Every statement is tied to a **bank account number**, which is this
project's one and only identifier — there is no login, no password, no
Supabase Auth anywhere in this app (see §12 for exactly what that trade-off
means). Uploading under an account number saves everything to Supabase
Postgres; an **admin console** (`/admin`) lets you browse every account,
every statement, and every credit-risk score stored.

Because Gemini is a cloud API, narration classification, the
unusual-transaction review, the short report, and the average-balance
estimate send transaction-level data (narrations, amounts, dates) to
Google when `GEMINI_API_KEY` is set — see §6 for exactly what each call
sends. The one exception is the credit-assessment conclusion, which sends
only the already-computed risk tier and factors, never raw transactions.
Every AI feature is entirely skipped, with no call made, when no key is
configured — the deterministic engines and the rule-based credit-risk
tier work fully offline either way.

That split — engines compute and persist every number, Gemini only
narrates, nothing requires a login — is the architecture in one sentence.

## 2. Request lifecycle

```
 account_number + CSV/XLSX/PDF file
      │
      ▼
 _normalize_account_number()   4-34 alphanumeric characters, else 422
      │
      ▼
 _validate_upload()            extension / size / MIME / magic-byte checks
      │
      ▼
 extract_document()            → list[ExtractedPage] (just gets raw text/rows)
      │
      ▼
 parse_statement()             → list[transaction dict] (date, description,
      │                           debit, credit, closing_balance, ...)
      │
      ├──────────────────────────────┐
      ▼                               ▼
 Deterministic engines           GeminiService (only if GEMINI_API_KEY is set)
 (always run)                    (best-effort, never blocks a result)
   - balance_engine                - classify()                    narration → category
     (+ detect_low_balance_         - calculate_average_balance()    (unverified)
      episodes())                  - detect_unusual_transactions()  (advisory)
   - income_engine                 - explain()                      short narrative
   - emi_engine                    - assess_trustworthiness()       narrates the
   - risk_engine                                                     trust engine's
   - foir_engine                                                    risk_tier, never
   - trust_engine (reads the                                        changes it
     engines above; never
     an LLM — see §5)
      │                               │
      └───────────────┬───────────────┘
                       ▼
          _persist_statement()   writes the account, statement, every
                                  transaction, daily balance, monthly
                                  metric, income source, loan obligation,
                                  risk flag, low-balance episode, AI-flagged
                                  unusual transaction, and the credit
                                  assessment to Supabase Postgres (§4)
                       │
                       ▼
              JSON response: summary, analysis (includes
              transaction_profile and low_balance_episodes),
              foir, credit_assessment (risk_tier + score +
              factors + ai_conclusion), ai_assistance (all
              Gemini output, separately labeled),
              verified_details, warnings, transactions
                       │
                       ▼
              frontend/index.html renders tabs:
              Overview (incl. the credit-risk assessment card) /
              Transactions / Risk flags (incl. low-balance episodes) /
              Gemini classifications
```

Nothing from the Gemini branch ever overwrites or feeds into the
deterministic branch. If `GEMINI_API_KEY` isn't set, the call fails, or
the model returns malformed output, the deterministic branch's result is
identical either way — the response just carries
`ai_assistance.status: "UNAVAILABLE"` (or a per-feature `..._status:
"FAILED"`) instead of AI content, and `credit_assessment.ai_conclusion`
is `"NOT_CONFIGURED"` or `"FAILED"` while `credit_assessment.risk_tier`
and its factors stay exactly as the trust engine computed them. A
database failure during `_persist_statement` is the one way this endpoint
can fail *after* the analysis succeeded — it surfaces as a 502 so the
caller knows the figures were computed but not saved (see §12 for the
one correctness caveat this implies).

## 3. Backend layout

```
backend/app/
├── main.py                  FastAPI app: validation, the one upload
│                             endpoint, the account/statement read
│                             endpoints, all response/persistence assembly
├── core/
│   └── config.py            Settings (env-driven: Supabase URL/key,
│                             Gemini key/model, thresholds)
├── services/
│   ├── document_extractor.py   File → raw page text (PDF via PyMuPDF/pdfplumber,
│   │                            XLSX via openpyxl, CSV decode, scanned images via
│   │                            optional PaddleOCR)
│   ├── transaction_parser.py   Raw page text/rows → structured transaction dicts;
│   │                            column-header detection, amount/direction parsing,
│   │                            never guesses a direction it can't support
│   ├── gemini_service.py       The only place in the codebase that talks to an LLM —
│   │                            every Gemini call, Pydantic-validated responses,
│   │                            retries, graceful failure (see §6)
│   └── supabase_store.py       `get_supabase()` (service_role client) plus two
│                                404-or-return helpers used by the read endpoints
└── engines/
    ├── balance_engine.py     Daily/monthly average balance, reconciliation checks,
    │                         RELIABLE vs PARTIAL vs INSUFFICIENT_DATA status, and
    │                         detect_low_balance_episodes() — groups consecutive
    │                         low-balance days into distinct episodes
    ├── income_engine.py      Recurring income detection by narration pattern +
    │                         consistency (amount within ±15%, ~monthly interval)
    ├── emi_engine.py         Recurring debit detection for loan-shaped narrations
    │                         (same consistency rule as income)
    ├── foir_engine.py        Fixed-obligation-to-income ratio from the two engines
    │                         above; explicitly UNAVAILABLE if income isn't established
    ├── risk_engine.py        Evidence-based flags: cheque/EMI/ECS returns, sudden
    │                         deposits/withdrawals, cash-deposit patterns, rapid
    │                         money movement, negative balance, low-balance streaks
    └── trust_engine.py       Rule-based credit-risk tier (LOW/MEDIUM/HIGH) from the
                              four engines above — see §5

backend/database/migrations/
└── 202612090001_multi_user_schema.sql   The only migration. Run it in the
                                          Supabase SQL editor before using
                                          this app — see §11.

frontend/
├── index.html               The analyzer: enter an account number, upload
│                             a statement, see the full breakdown.
└── admin.html                The admin console: every account, every
                               statement, every credit-risk score, no login.
```

Every engine is a pure function over the parsed transaction list — no I/O,
no LLM calls, no hidden state. That's what makes them unit-testable
(`backend/tests/test_financial_engines.py`, `test_trust_engine.py`) and
what makes their output trustworthy enough to label "verified" in the API
response and to persist as-is.

## 4. The deterministic engines, briefly

- **Balance engine** — carries the last known closing balance forward
  across days with no transaction, computes daily and monthly average
  balance, and refuses to report an `overall_average_balance` unless the
  period is complete and reconciles (`status: RELIABLE`); otherwise it
  reports `PARTIAL`/`INSUFFICIENT_DATA` and says why in `warnings`, rather
  than silently returning a number computed from incomplete data. Its
  `detect_low_balance_episodes()` function groups that same gap-free
  daily-balance series into distinct dips below the configured threshold
  (`LOW_BALANCE_THRESHOLD`, default ₹1000) — three consecutive low days
  count as one episode, not three, so `low_balance_episode_count` answers
  "how many times did this happen," not "how many days was it low."
- **Income engine** — classifies each credit's narration (salary, rental,
  interest, business, cash, internal transfer, loan disbursement,
  reversal, unknown), groups by source, and only calls something
  "recurring income" if it recurs ≥2 times, stays within ±15% of itself,
  and lands roughly a month apart each time. Internal transfers and loan
  disbursements are explicitly excluded from income by category.
- **EMI engine** — the same recurring-pattern logic applied to debits with
  loan-shaped narrations (`emi`, `home loan`, `nach`, `ecs`, …), explicitly
  excluding non-loan recurring debits (insurance, utilities, subscriptions).
- **FOIR engine** — a pure ratio of existing (and optionally proposed) EMI
  to the income engine's monthly figure; returns `UNAVAILABLE` rather than
  a misleading percentage when income wasn't established.
- **Risk engine** — a fixed set of narration- and pattern-based rules
  (see the table in [`sample_data/testing_dataset/SUMMARY.md`](sample_data/testing_dataset/SUMMARY.md)
  for every flag type with real examples): returned/failed payments,
  amounts far above the statement's own median (and above an absolute
  floor, to avoid flagging small accounts for being small), cash-deposit
  narrations, a large credit followed closely by a similar-sized transfer
  out, negative closing balances, and repeated low-balance days. Every
  flag carries its `evidence` and `detection_rule` so a reviewer can see
  exactly why it fired.
- **Trust engine** ([backend/app/engines/trust_engine.py](backend/app/engines/trust_engine.py)) —
  the credit-risk tier (`LOW`/`MEDIUM`/`HIGH`) behind `credit_assessment`
  in the API response and in the `credit_assessments` table. It is a pure,
  auditable point-deduction scorer over the output of the four engines
  above (recurring-income consistency, FOIR band, balance reliability and
  low-balance days, and risk-flag severity/count), returned alongside a
  `factors` list that names every deduction. It refuses to score a
  statement with fewer than `MIN_TRANSACTIONS` (15) rows or less than
  `MIN_PERIOD_DAYS` (25) days of history (`status: "INSUFFICIENT_DATA"`),
  and any `HIGH`-severity risk flag or a statement with no established
  income forces the tier to `HIGH` regardless of score (`hard_override`).
  This engine never calls an LLM and never changes based on Gemini's
  availability. Like every other engine, it is explicitly evidence for a
  human reviewer, not a lending decision (see §12).

## 5. The Gemini integration

`GeminiService` ([backend/app/services/gemini_service.py](backend/app/services/gemini_service.py))
is the only place in the codebase that talks to an LLM. Every call is
best-effort (two retries, then a typed `None`/failure status — the caller
always has a safe fallback), calls Gemini's `generateContent` REST
endpoint directly over `httpx` (no SDK dependency), and uses
`responseSchema`/`responseMimeType: "application/json"` plus a
Pydantic model to validate the shape of what comes back:

| Call | Input sent to Google | Output | Status in response |
| --- | --- | --- | --- |
| `classify()` | unique narrations, batched 20/call | category + counterparty + confidence per narration | `ai_assistance.classification_status` |
| `calculate_average_balance()` | the engine's own daily balances | one number, explicitly labeled unverified | `ai_assistance.average_balance_estimate_status` |
| `detect_unusual_transactions()` | all transactions (date/narration/amounts), batched 25/call, plus totals for context | per-transaction severity + one-sentence reason, index-validated per batch | `ai_assistance.unusual_transactions_status` |
| `explain()` | the engine's own computed figures + flag counts | ≤100-word narrative | `ai_assistance.short_report_status` |
| `assess_trustworthiness()` | only the trust engine's already-computed `risk_tier` + `factors` — never raw transactions | `conclusion` + up to 4 `key_reasons`, bounded to the supplied tier | `credit_assessment.ai_conclusion.status` |

`GeminiService.configured()` returns `False` whenever `GEMINI_API_KEY` is
unset, which is the out-of-the-box state; every call above short-circuits
to `None` immediately in that case, with zero network calls made.

Design points worth knowing if you touch this file:

- **`assess_trustworthiness()` sends only the computed tier, not the
  statement.** The system prompt instructs the model to restate the exact
  `risk_tier` it was given, and the service rejects (and retries, then
  fails closed to `None`) any response whose `risk_tier` doesn't match
  what was sent — the model narrates the tier, it never gets to pick a
  different one.
- **`detect_unusual_transactions()` re-indexes each batch to 0..N-1 before
  sending it to the model**, and maps back to the caller's original index
  afterward, since each batch is validated independently of the others.
- **`UnusualTransactionBatch.unusual_transactions` defaults to `[]`.** A
  model can return a bare `{}` when it finds nothing to flag; treating
  that as "zero flags" instead of a schema violation avoids spurious
  `FAILED` statuses for the common "nothing unusual" case.
- **Risk flags are never produced by Gemini.** `detect_unusual_transactions`
  is explicitly prompted as a supplementary, advisory pass and its output
  is kept in its own `unusual_transactions` table/response array, tagged
  `source: "GEMINI_AI_ADVISORY"`, never merged into `analysis.risks` or
  counted in `summary.risk_flag_count`.

## 6. API surface

There is exactly one set of endpoints — no authenticated/unauthenticated
split, because there is no authentication anywhere in this app (§12):

- `GET /health` — liveness.
- `GET /` — the analyzer (`frontend/index.html`).
- `GET /admin` — the admin console (`frontend/admin.html`).
- `POST /api/v1/analyze` — `account_number` (form field) + `file`
  (CSV/XLSX/PDF/JPG/PNG). Runs the full pipeline (§2), persists every
  result to Supabase under that account number, and returns it. The
  account is created automatically on its first statement.
- `GET /api/v1/accounts` — every account on file (`page`/`page_size`
  paginated), each with its cached `latest_risk_tier`/`latest_credit_score`
  and `total_statements`. This is what the admin console's accounts table
  calls.
- `GET /api/v1/accounts/{account_number}` — one account's profile plus
  every statement it has uploaded (summary row per statement — totals,
  FOIR, risk-flag count, low-balance-episode count). 404 if the account
  number has no statements.
- `GET /api/v1/statements/{statement_id}` — one statement's full
  breakdown: every transaction, risk flag, AI-flagged unusual transaction,
  income source, loan obligation, daily balance, monthly metric,
  low-balance episode, and its credit assessment (tier, score, factors,
  AI conclusion). 404 if the statement doesn't exist.

## 7. Frontend

Two static pages, no build step, no framework — plain HTML/CSS/vanilla JS,
served directly by FastAPI.

- **`frontend/index.html`** (`/`) — an account-number field plus a file
  input. Posts both to `/api/v1/analyze` and renders four tabs: Overview
  (metrics — including the normal/typical credit and debit ranges and the
  credit-risk tier — the rule-based credit-risk assessment card with its
  factor list and Gemini's narrative conclusion when configured, Gemini
  short report, verified details, warnings), Transactions (every row, with
  a "Gemini flag" column for anything Gemini separately flagged),
  Risk flags (the rule-engine's evidence-backed flags, the low-balance
  episodes list, and a separate "Gemini AI-flagged unusual transactions"
  section), and Gemini classifications (narration → category table). The
  separation between verified and advisory content is visual as well as
  structural.
- **`frontend/admin.html`** (`/admin`) — three drill-down views backed
  entirely by the read endpoints in §6: all accounts → one account's
  statements → one statement's full breakdown (transactions, risk flags,
  low-balance episodes, income/loan evidence, and the credit assessment
  with its score and factors). No login gate — see §12.

## 8. Testing

`backend/tests/` (42 tests, run via `pytest`, no live Gemini API key or
real Supabase project required):

- `test_financial_engines.py`, `test_transaction_parser.py` — unit tests
  per engine/parser, direct function calls, including
  `detect_low_balance_episodes()`'s episode-grouping behavior.
- `test_trust_engine.py` — unit tests for the credit-risk scorer: the
  `INSUFFICIENT_DATA` guards, the `HIGH`-flag and no-income hard
  overrides, and the FOIR-band scoring.
- `test_scenarios.py` — fixture-driven scenario tests
  (`tests/fixtures/scenarios.json`).
- `test_sample_dataset.py` — pins the original 10-user
  `sample_data/*.csv` fixture (exactly 10 files, 100 rows each) and asserts
  specific known flags/figures per user; this is the regression net for
  the generator in `backend/scripts/generate_synthetic_dataset.py`.
- `test_api.py` — full-stack `TestClient` tests against `/api/v1/analyze`
  and the account/statement read endpoints. `GeminiService` is
  monkeypatched to typed fakes (or a simple `configured() -> False` stub).
  Supabase is never touched for real: a small in-memory `FakeSupabaseClient`
  in this test file stands in for the supabase-py query builder
  (`table().select/insert/upsert/update().eq().order().range().maybe_single().execute()`)
  so persistence logic is exercised and asserted on without a live
  database or network access.

A second, larger fixture — `sample_data/testing_dataset/` (20 users, 2000
transactions, generated by `backend/scripts/generate_testing_dataset.py`)
— exists for manual/exploratory testing across a wider mix of clean,
mixed, and adversarial-pattern profiles; it is intentionally not wired
into the pytest suite (see its own
[SUMMARY.md](sample_data/testing_dataset/SUMMARY.md) for what each profile
contains and which flags it actually triggers).

## 9. Configuration

Everything in [`backend/app/core/config.py`](backend/app/core/config.py),
sourced from `backend/.env` (see `.env.example`):

| Setting | Default | Purpose |
| --- | --- | --- |
| `SUPABASE_URL` | empty | Your Supabase project URL. Required — this app has no in-memory fallback; every upload persists. |
| `SUPABASE_SERVICE_ROLE_KEY` | empty | The backend's only Supabase credential. It bypasses RLS entirely, which is fine here because there is no RLS (§12) and no other credential (anon key, user JWT) is used anywhere. |
| `GEMINI_API_KEY` | empty | Enables every `GeminiService` call. Without it, every AI feature is skipped with no network call and `credit_assessment.ai_conclusion.status` is `"NOT_CONFIGURED"` — everything else is unaffected. Get a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey). |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model name for every Gemini call |
| `MAX_UPLOAD_BYTES` | 20 MB | Upload size ceiling, enforced before parsing |
| `LOW_BALANCE_THRESHOLD` | 1000 | Both the risk engine's low-balance-day threshold and the low-balance-episode threshold |
| `RISK_SUDDEN_MULTIPLIER` / `RISK_SUDDEN_MINIMUM` | 5 / 10000 | Sudden-deposit/withdrawal thresholds (× statement's own median, with an absolute floor) |
| `ALLOWED_ORIGINS` | `http://localhost:5173` | CORS allow-list |

Before running this app against a real Supabase project, open the SQL
editor there and run
[`backend/database/migrations/202612090001_multi_user_schema.sql`](backend/database/migrations/202612090001_multi_user_schema.sql)
once. It creates every table this app uses, assuming a fresh project —
there is no migration runner script, and this project has exactly one
migration file at a time by design: when the schema changes again,
replace this file's contents rather than stacking a second one, since
there is no production data here worth an incremental migration path. If
you're migrating an *existing* project that already ran an older version
of this schema, drop its tables first (`drop table if exists
public.<name> cascade;` for each) before running this file.

Scanned (image-only) PDFs need the optional OCR stack — uncomment
`paddleocr`/`paddlepaddle` in `backend/requirements.txt` and install them.
Text-layer PDFs (the common case for bank-issued statements) need
nothing beyond the default install.

## 10. Explicit non-goals / what this is not

- **Not access-controlled, by deliberate choice.** There is no login, no
  password, and no RLS anywhere in this app. The bank account number is
  the only "identity," and anyone who knows or guesses one can view or add
  to its data through `/api/v1/analyze` or `GET /api/v1/accounts/...`; the
  admin console at `/admin` has no gate at all and lists every account on
  file to anyone who opens it. This is an explicit trade-off made for a
  learning/practice project, not an oversight — **do not deploy this
  anywhere it would be reachable by anyone other than you**, and treat it
  as a prototype for the analysis logic, not a template for handling real
  customers' financial data.
- **Not transactionally safe across the whole upload.** `_persist_statement`
  issues its inserts as a sequence of separate Supabase calls, not one
  database transaction (PostgREST doesn't expose multi-statement
  transactions to this client). If a failure happens partway through, the
  statement row can end up `status: "COMPLETED"` with some child rows
  (transactions, risk flags, …) missing. Acceptable for a learning project;
  would need an RPC-based transaction or a saga/cleanup step before this
  schema could be trusted in anything resembling production.
- **Not an auto-approve/auto-deny engine.** `credit_assessment` produces
  a rule-based risk tier and the evidence behind it (and, optionally, a
  Gemini-written narrative bounded to that same evidence) for a human or
  downstream policy to weigh — never a go/no-go verdict rendered by this
  app. The same is true of FOIR, income, and risk flags on their own.
- **Not a fraud detector.** Risk flags, the trust engine's factors, and
  Gemini's advisory observations are all explicitly prompted/documented
  as *observations for review*, never as proof of fraud or wrongdoing —
  this wording is enforced in the system prompts themselves, not just
  the UI copy.
- **Not multi-account aware per statement.** One upload = one account
  number's continuous balance history. This is why
  `sample_data/testing_dataset/combined_2000_transactions.csv` is
  explicitly documented as a bulk/throughput fixture, not something to
  upload through the app.
