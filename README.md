# Bank Statement Analyzer

Upload a `.csv`, `.xlsx`, or PDF statement under a bank account number and get
transaction totals, balance analysis, normal credit/debit ranges, recurring income
estimates, observed EMI/FOIR, low-balance-episode counts, evidence-based risk flags,
and a rule-based credit-risk tier (LOW/MEDIUM/HIGH) with the factors behind it —
every number and the tier itself are always computed by this app, never by an LLM.
Everything is saved to Supabase, keyed by account number, and browsable in the
built-in admin console.

**There is no login anywhere in this app.** The bank account number is the only
identifier; anyone who enters one can view or add to that account's data, and the
admin console lists every account to anyone who opens it. This is a deliberate
choice for a learning/practice project — see
[ARCHITECTURE.md §10](ARCHITECTURE.md#10-explicit-non-goals--what-this-is-not) before
considering this for anything beyond your own machine.

## Set up Supabase (one time)

1. Create a Supabase project (or use an existing one) and copy its URL and
   `service_role` key into `backend/.env` (see `backend/.env.example`):
   ```
   SUPABASE_URL=https://your-project.supabase.co
   SUPABASE_SERVICE_ROLE_KEY=your-service-role-key
   ```
2. Open that project's SQL editor and run
   [`backend/database/migrations/202612090001_multi_user_schema.sql`](backend/database/migrations/202612090001_multi_user_schema.sql)
   once (assumes a fresh project with no older version of this schema already
   present).

## Run on Windows

From the repository root in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001
```

Open `http://127.0.0.1:8001`, enter a bank account number, choose a CSV, `.xlsx`, or
PDF file, then click **Analyze statement**. Open `http://127.0.0.1:8001/admin` to
browse every account, statement, and credit-risk score stored.

Statements need recognizable date, narration, and debit/credit or amount columns
(scanned, image-only PDFs need the optional PaddleOCR dependency — see
[`backend/requirements.txt`](backend/requirements.txt)). Unknown transaction
categories and unreliable calculations are explicitly marked instead of guessed.

The app always computes a rule-based credit-risk tier (LOW/MEDIUM/HIGH) from the
statement's recurring income, FOIR, balance history, and risk flags, with every
contributing factor listed. It also counts low-balance **episodes** — consecutive
low-balance days collapsed into one dip, not counted per day — against the
`LOW_BALANCE_THRESHOLD` (default ₹1000). Risk flags, FOIR, episode counts, and the
credit-risk tier are always calculated by the rules and financial engines, never by
an LLM.

If `GEMINI_API_KEY` is set (get one at
[aistudio.google.com/apikey](https://aistudio.google.com/apikey)), the app also uses
Gemini 2.5 Flash to suggest transaction categories, estimate the average of observed
daily balances, independently review the transactions for unusual activity, write a
cautious explanation, and write a short plain-language conclusion for the credit-risk
tier. For that last one, Gemini receives only the already-computed tier and factors,
never the raw statement, and it cannot change the tier itself; the other four calls
do send transaction-level data (narrations, amounts, dates) to Google's API. The
results tabs show the evidence behind risk flags, the narrations Gemini classified,
and the transactions Gemini separately flagged as worth a second look. Without a key,
every AI feature is skipped with no network call — the deterministic analysis, the
risk tier, and its factors are still fully shown. The Gemini balance estimate is
labeled unverified and never replaces the app's calculated average, and Gemini's
unusual-transaction review is a supplementary, advisory pass shown alongside the
rule-based risk flags, never merged into them. AI text, classifications,
unusual-transaction flags, and the credit-risk conclusion are all advisory, not proof
of fraud or wrongdoing, and none of this is a lending decision — it's evidence for a
human reviewer.

Example files for 10 synthetic users (100 transactions each) are in
[`sample_data/`](sample_data/README.md).

## Verify

From `backend`:

```powershell
python -m pytest
```

Tests mock `GeminiService` and Supabase (a small in-memory fake), so no API key,
Supabase project, or network access is needed to run them.
