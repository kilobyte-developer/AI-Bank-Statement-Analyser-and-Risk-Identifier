# Execution guide

## 1. Prerequisites

- Python 3.11 (the `py` launcher on this machine may default to a broken
  3.12 registration — use `py -3.11` explicitly, or point directly at
  `...\Python311\python.exe` if `py -3.11` fails).
- A Supabase project — this app requires one; every upload is persisted
  (see §2). Running tests does not require one (§8).
- (Optional) A Gemini API key if you want the AI-assisted features — see
  §7. Everything else works with no additional setup.

## 2. Set up Supabase (first time only)

1. Create a **new** Supabase project and note its URL and `service_role`
   key (Project Settings → API). This migration assumes a fresh project;
   if you're reusing one that already ran an older version of this
   schema, drop its tables first.
2. Open that project's SQL editor and run
   [`backend/database/migrations/202612090001_multi_user_schema.sql`](backend/database/migrations/202612090001_multi_user_schema.sql)
   once. It creates every table this app uses.
3. Copy `backend/.env.example` to `backend/.env` and fill in:
   ```
   SUPABASE_URL=https://your-project.supabase.co
   SUPABASE_SERVICE_ROLE_KEY=your-service-role-key
   ```

## 3. Create the virtual environment (first time only)

From the repository root:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

## 4. Start the backend

```powershell
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001
```

Leave this window running. `--reload` means code edits apply automatically
without restarting (`.env` changes still need a manual restart).

## 5. Open the app

- **http://127.0.0.1:8001** — the analyzer: enter a bank account number,
  upload a statement, see the breakdown.
- **http://127.0.0.1:8001/admin** — the admin console: every account,
  every statement, every credit-risk score stored, no login.

## 6. Upload a statement

Enter any account number (4-34 letters/digits — it does not need to be a
real account, this is just the storage key) and use any file from:
- [`sample_data/`](sample_data/README.md) — original 10-user fixture.
- [`sample_data/testing_dataset/`](sample_data/testing_dataset/SUMMARY.md) —
  20-user fixture (clean/mixed/malicious mix); upload the individual
  `test_user_NN.csv` files, **not** `combined_2000_transactions.csv`, which
  is a multi-account bulk file not meant for direct upload.
- A real PDF bank statement works too, as long as it has a text layer
  (most bank-issued PDFs do). Scanned/image-only PDFs need the optional
  PaddleOCR dependency — see `backend/requirements.txt`.

Click **Analyze statement**, then open `/admin` and click through to that
account to see the same data from the admin side.

## 7. (Optional) Enable the Gemini-powered features

Without any setup, you still get: transaction totals, balance analysis,
normal credit/debit ranges, recurring income, observed EMI/FOIR,
low-balance-episode counts, rule-based risk flags, and the rule-based
credit-risk tier (LOW/MEDIUM/HIGH) with its factors on the **Overview**
tab's **Credit risk assessment** card — none of this uses an LLM, and all
of it is saved to Supabase regardless.

To also get AI-suggested transaction categories, an independent
unusual-transaction review, a short narrative report, and a plain-language
conclusion for the credit-risk tier, get a key at
[aistudio.google.com/apikey](https://aistudio.google.com/apikey), then add
to `backend\.env`:

```
GEMINI_API_KEY=your-key-here
```

Restart the backend (`--reload` does not pick up `.env` changes) and
re-upload. Confirm it worked: in the **Overview** tab, "Gemini short
report" should contain generated text instead of saying AI features are
unavailable. Note that unlike the credit-risk conclusion (which sends only
the already-computed tier and factors), classification and the
unusual-transaction review send transaction-level data to Google's API —
skip this step if you'd rather keep the statement's contents off Google's
servers (it is still saved to your own Supabase project either way).

## 8. Run tests

```powershell
cd backend
..\.venv\Scripts\python.exe -m pip install pytest pytest-asyncio   # first time only
..\.venv\Scripts\python.exe -m pytest
```

Tests mock `GeminiService` and Supabase (a small in-memory fake in
`tests/test_api.py`), so no API key, Supabase project, or network access
is needed for this step.

## 9. Regenerate the 20-user test dataset (optional)

```powershell
.\.venv\Scripts\python.exe backend\scripts\generate_testing_dataset.py
```

Deterministic (seeded) — overwrites `sample_data/testing_dataset/` with
identical content.
