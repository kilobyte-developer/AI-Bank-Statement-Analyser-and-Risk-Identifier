# Bank Statement Analyzer

Upload a `.csv`, `.xlsx`, or PDF statement and get transaction totals, balance
analysis, normal credit/debit ranges, recurring income estimates, observed EMI/FOIR,
evidence-based risk flags, and a rule-based credit-risk tier (LOW/MEDIUM/HIGH) with
the factors behind it. This simple local workflow needs no Supabase account, access
token, or database. A Gemini API key is an optional enhancement — every number and
the risk tier itself are always computed by this app, never by the model.

## Run on Windows

From the repository root in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001
```

Open `http://127.0.0.1:8001`, choose a CSV, `.xlsx`, or PDF file, then click **Analyze
statement**. Only run this development server on your own computer; the local upload
endpoint does not require sign-in.

The upload is processed in memory and is not saved. Refreshing the page clears the
displayed results. Statements need recognizable date, narration, and debit/credit or
amount columns (scanned, image-only PDFs need the optional PaddleOCR dependency —
see [`backend/requirements.txt`](backend/requirements.txt)). Unknown transaction
categories and unreliable calculations are explicitly marked instead of guessed.

The app always computes a rule-based credit-risk tier (LOW/MEDIUM/HIGH) from the
statement's recurring income, FOIR, balance history, and risk flags, with every
contributing factor listed — this never uses an LLM. Risk flags, FOIR, and the
credit-risk tier are always calculated by the rules and financial engines, never
by an LLM.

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

The authenticated Supabase API and migration remain available for later deployment
work; they are not needed for this local upload flow.
