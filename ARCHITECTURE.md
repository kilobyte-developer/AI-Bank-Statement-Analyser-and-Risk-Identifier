# Architecture

## 1. Problem statement

Lenders, credit-risk teams, and individuals need to turn a raw bank
statement (PDF, scanned image, CSV, or Excel) into decision-useful signals:
how much money moves in and out, what counts as a normal transaction size
for this account, what the account's recurring income and debt
obligations actually are, whether anything in the statement looks risky
enough to warrant a human's attention, and — pulling all of that
together — how much credit risk the statement's evidence actually
points to, without:

- trusting a black-box score with no evidence trail, or
- needing a loan officer to manually read hundreds of transaction lines.

This project solves that with a **two-layer design**: a deterministic,
auditable financial engine (balance, income, EMI, FOIR, risk flags, and a
rule-based credit-risk tier — see §5's trust engine) that does every
calculation and every risk determination, plus one optional cloud LLM
integration (Gemini 2.5 Flash) that adds advisory narrative, suggested
categories, and a supplementary pass for unusual transactions — and is
never the source of a number or a verdict the app relies on. The trust
engine's risk tier exists, and does not change, whether or not Gemini is
configured or reachable.

Because Gemini is a cloud API, narration classification, the
unusual-transaction review, the short report, and the average-balance
estimate do send transaction-level data (narrations, amounts, dates) to
Google when `GEMINI_API_KEY` is set — see §6 for exactly what each call
sends. The one exception is the credit-assessment conclusion, which sends
only the already-computed risk tier and factors, never raw transactions.
Every AI feature is entirely skipped, with no call made, when no key is
configured — the deterministic engines and the rule-based credit-risk
tier work fully offline either way.

That split is the single most important architectural decision in this
codebase, and it shows up everywhere below.

## 2. Two ways to run it

| | Local upload flow | Authenticated flow |
| --- | --- | --- |
| Entry point | `POST /api/v1/analyze` | `POST /api/v1/statements/upload` + REST resource endpoints |
| Auth | None | Supabase bearer token (`require_user`) |
| Persistence | None — processed in memory, response returned, nothing saved | Supabase Postgres + Storage (statement file, transactions, risk flags, reports) |
| UI | [`frontend/index.html`](frontend/index.html), served at `/` | Not implemented in this repo; the API exists for a future authenticated client |
| Formats | CSV, XLSX, PDF (text-layer PDFs; scanned/image PDFs need the optional OCR dependency, see §11) | PDF, JPG, PNG, CSV, XLSX |
| Intended use | Try the analyzer today, no setup required; the AI features additionally need a `GEMINI_API_KEY` | Multi-user product with history, built but not wired to a frontend yet |

Both flows share the same parsing, engines, and `GeminiService` — they are
two front doors onto one analysis core, not two separate implementations.
The local flow is what [`EXECUTION.md`](EXECUTION.md) walks through and
what most contributors will exercise day to day.

## 3. Request lifecycle (local upload flow)

```
 CSV/XLSX/PDF file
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
   - income_engine                 - calculate_average_balance()    (unverified)
   - emi_engine                    - detect_unusual_transactions()  (advisory)
   - risk_engine                   - explain()                      short narrative
   - foir_engine                   - assess_trustworthiness()       narrates the
   - trust_engine (reads the                                        trust engine's
     five engines above; never                                     risk_tier, never
     an LLM — see §5)                                               changes it
      │                               │
      └───────────────┬───────────────┘
                       ▼
              JSON response: summary, analysis (includes
              transaction_profile — typical credit/debit
              ranges), foir, credit_assessment (risk_tier +
              factors + ai_conclusion), ai_assistance (all
              Gemini output, separately labeled),
              verified_details, warnings, transactions
                       │
                       ▼
              frontend/index.html renders tabs:
              Overview (incl. the credit-risk assessment card) /
              Transactions / Risk flags / Gemini classifications
```

Nothing from the Gemini branch ever overwrites or feeds into the
deterministic branch. If `GEMINI_API_KEY` isn't set, the call fails, or
the model returns malformed output, the deterministic branch's result is
identical either way — the response just carries
`ai_assistance.status: "UNAVAILABLE"` (or a per-feature `..._status:
"FAILED"`) instead of AI content, and `credit_assessment.ai_conclusion`
is `"NOT_CONFIGURED"` or `"FAILED"` while `credit_assessment.risk_tier`
and its factors stay exactly as the trust engine computed them.

## 4. Backend layout

```
backend/app/
├── main.py                  FastAPI app, both endpoint families, response assembly
├── core/
│   ├── config.py            Settings (env-driven: Gemini key/model, Supabase, thresholds)
│   └── security.py          Supabase bearer-token verification (authenticated flow only)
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
│   └── supabase_store.py       Supabase client + statement-ownership lookups
│                                (authenticated flow only)
└── engines/
    ├── balance_engine.py     Daily/monthly average balance, reconciliation checks,
    │                         RELIABLE vs PARTIAL vs INSUFFICIENT_DATA status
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
```

Every engine is a pure function over the parsed transaction list — no I/O,
no LLM calls, no hidden state. That's what makes them unit-testable
(`backend/tests/test_financial_engines.py`) and what makes their output
trustworthy enough to label "verified" in the API response.

## 5. The deterministic engines, briefly

- **Balance engine** — carries the last known closing balance forward
  across days with no transaction, computes daily and monthly average
  balance, and refuses to report an `overall_average_balance` unless the
  period is complete and reconciles (`status: RELIABLE`); otherwise it
  reports `PARTIAL`/`INSUFFICIENT_DATA` and says why in `warnings`, rather
  than silently returning a number computed from incomplete data.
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
  in the API response. It is a pure, auditable point-deduction scorer
  over the output of the four engines above (recurring-income
  consistency, FOIR band, balance reliability and low-balance days, and
  risk-flag severity/count), returned alongside a `factors` list that
  names every deduction. It refuses to score a statement with fewer than
  `MIN_TRANSACTIONS` (15) rows or less than `MIN_PERIOD_DAYS` (25) days
  of history (`status: "INSUFFICIENT_DATA"`), and any `HIGH`-severity
  risk flag or a statement with no established income forces the tier to
  `HIGH` regardless of score (`hard_override`). This engine never calls
  an LLM and never changes based on Gemini's availability — it is the
  same "engines compute, AI only narrates" split described in §1, applied
  to the one piece of this project that previously had no deterministic
  answer at all. Like every other engine, it is explicitly evidence for a
  human reviewer, not a lending decision (see §12).

## 6. The Gemini integration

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
to `None` immediately in that case, with zero network calls made. This is
checked once per request (`if gemini.configured():` in `main.py`) rather
than per call.

Design points worth knowing if you touch this file:

- **`assess_trustworthiness()` sends only the computed tier, not the
  statement.** The system prompt instructs the model to restate the exact
  `risk_tier` it was given, and the service rejects (and retries, then
  fails closed to `None`) any response whose `risk_tier` doesn't match
  what was sent — the model narrates the tier, it never gets to pick a
  different one.
- **`detect_unusual_transactions()` re-indexes each batch to 0..N-1 before
  sending it to the model**, and maps back to the caller's original index
  afterward. The batches are sliced from a list whose items already carry
  a *global* index; sending that global index as-is and then validating it
  against the batch's *local* length would fail index validation for
  every item past the first batch — this is why each batch is re-indexed
  locally first.
- **`UnusualTransactionBatch.unusual_transactions` defaults to `[]`.**
  A model can return a bare `{}` when it finds nothing to flag; treating
  that as "zero flags" instead of a schema violation avoids spurious
  `FAILED` statuses for the common "nothing unusual" case.
- **Risk flags are never produced by Gemini.** `detect_unusual_transactions`
  is explicitly prompted as a supplementary, advisory pass ("a separate
  rule-based system already produces this statement's verified risk
  flags") and its output is kept in its own `ai_assistance.unusual_transactions`
  array, tagged `source: "GEMINI_AI_ADVISORY"`, never merged into
  `analysis.risks` or counted in `summary.risk_flag_count`.

## 7. API surface (local flow)

- `GET /health` — liveness.
- `GET /api/config` — public Supabase URL/anon key only (never the service
  role key).
- `GET /` — serves the frontend page.
- `POST /api/v1/analyze` — the whole pipeline in one call; see §3. Accepts
  CSV, XLSX, and PDF. A PDF with no extractable text layer (a scanned
  statement) falls back to OCR, which requires the optional PaddleOCR
  dependency (§11); without it, such a PDF fails with a clear 422 rather
  than a silent empty result.

## 8. API surface (authenticated flow)

Everything under `/api/v1/statements...` requires a Supabase bearer token
(`require_user` in `core/security.py`, which verifies the token against
Supabase Auth on every request — no local JWT secret is held). Statement
files land in Supabase Storage; transactions, daily balances, income
sources, loan obligations, risk flags, monthly metrics, and the AI report
land in Postgres tables defined in
[`backend/database/migrations/202612080001_initial_schema.sql`](backend/database/migrations/202612080001_initial_schema.sql),
all under row-level security scoped to `auth.uid()`. `upload_statement`
runs the same extractor → parser → engines → `GeminiService` pipeline as
the local flow, then persists each stage's output and updates
`bank_statements.status` through `PENDING → PROCESSING → COMPLETED`/`FAILED`.
This flow exists in the API but has no frontend in this repo yet. It does
not yet compute `credit_assessment` — `_persist_analysis` predates the
trust engine and would need the same wiring §3 shows for the local flow.

## 9. Frontend

A single static page, no build step, no framework — plain HTML/CSS/vanilla
JS (`frontend/index.html`), served directly by FastAPI. It posts the file
to `/api/v1/analyze` and renders four tabs: Overview (metrics — including
the normal/typical credit and debit ranges and the credit-risk tier —
the rule-based credit-risk assessment card with its factor list and
Gemini's narrative conclusion when configured, Gemini short report,
verified details, warnings), Transactions (every row, with a
"Gemini flag" column showing severity + a hover tooltip with Gemini's
reason for any row it flagged), Risk flags (the rule-engine's evidence-
backed flags, plus a clearly separate "Gemini AI-flagged unusual
transactions" section), and Gemini classifications (narration → category
table). The separation between verified and advisory content is visual as
well as structural — advisory sections are explicitly labeled unverified
everywhere they appear.

## 10. Testing

`backend/tests/` (34 tests, run via `pytest`, no Supabase and no live
Gemini API key required — `GeminiService` is monkeypatched to typed
fakes, or simply left unconfigured):

- `test_financial_engines.py`, `test_transaction_parser.py` — unit tests
  per engine/parser, direct function calls.
- `test_trust_engine.py` — unit tests for the credit-risk scorer: the
  `INSUFFICIENT_DATA` guards, the `HIGH`-flag and no-income hard
  overrides, and the FOIR-band scoring.
- `test_scenarios.py` — fixture-driven scenario tests
  (`tests/fixtures/scenarios.json`).
- `test_sample_dataset.py` — pins the original 10-user
  `sample_data/*.csv` fixture (exactly 10 files, 100 rows each) and asserts
  specific known flags/figures per user; this is the regression net for
  the generator in `backend/scripts/generate_synthetic_dataset.py`.
- `test_api.py` — full-stack `TestClient` tests against `/api/v1/analyze`,
  with `GeminiService` monkeypatched to typed fakes (or a simple
  `configured() -> False` stub) so the success/partial-failure/unconfigured
  paths are all exercised deterministically, plus a PDF-upload test that
  builds a real PDF in-memory with PyMuPDF.

A second, larger fixture — `sample_data/testing_dataset/` (20 users, 2000
transactions, generated by `backend/scripts/generate_testing_dataset.py`)
— exists for manual/exploratory testing across a wider mix of clean,
mixed, and adversarial-pattern profiles; it is intentionally not wired
into the pytest suite (see its own
[SUMMARY.md](sample_data/testing_dataset/SUMMARY.md) for what each profile
contains and which flags it actually triggers).

## 11. Configuration

Everything in [`backend/app/core/config.py`](backend/app/core/config.py),
sourced from `backend/.env` (see `.env.example`):

| Setting | Default | Purpose |
| --- | --- | --- |
| `GEMINI_API_KEY` | empty | Enables every `GeminiService` call (classification, unusual-transaction review, short report, average-balance estimate, and the credit-assessment narrative). Without it, every AI feature is skipped with no network call and `credit_assessment.ai_conclusion.status` is `"NOT_CONFIGURED"` — everything else is unaffected. Get a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey). |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model name for every Gemini call |
| `SUPABASE_URL` / `SUPABASE_ANON_KEY` / `SUPABASE_SERVICE_ROLE_KEY` | empty | Authenticated flow only; local flow works with none of these set |
| `MAX_UPLOAD_BYTES` | 20 MB | Upload size ceiling, enforced before parsing |
| `LOW_BALANCE_THRESHOLD` | 1000 | Risk engine's low-balance-day threshold |
| `RISK_SUDDEN_MULTIPLIER` / `RISK_SUDDEN_MINIMUM` | 5 / 10000 | Sudden-deposit/withdrawal thresholds (× statement's own median, with an absolute floor) |
| `ALLOWED_ORIGINS` | `http://localhost:5173` | CORS allow-list |

Scanned (image-only) PDFs need the optional OCR stack — uncomment
`paddleocr`/`paddlepaddle` in `backend/requirements.txt` and install them.
Text-layer PDFs (the common case for bank-issued statements) need
nothing beyond the default install.

## 12. Explicit non-goals / what this is not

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
- **Not multi-account aware.** One upload = one account's continuous
  balance history. This is why
  `sample_data/testing_dataset/combined_2000_transactions.csv` is
  explicitly documented as a bulk/throughput fixture, not something to
  upload through the app.
- **Not persistent by default.** The local flow (the one most people will
  use) keeps nothing after the response is returned.
