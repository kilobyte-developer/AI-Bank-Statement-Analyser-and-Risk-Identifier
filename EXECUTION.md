# Execution guide

## 1. Prerequisites

- Python 3.11 (the `py` launcher on this machine may default to a broken
  3.12 registration — use `py -3.11` explicitly, or point directly at
  `...\Python311\python.exe` if `py -3.11` fails).
- (Optional) A Gemini API key if you want the AI-assisted features — see
  §6. Everything else works with no additional setup.

## 2. Create the virtual environment (first time only)

From the repository root:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

## 3. Start the backend

```powershell
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001
```

Leave this window running. `--reload` means code edits apply automatically
without restarting.

## 4. Open the app

Browse to **http://127.0.0.1:8001** — this single server serves both the
API and the frontend page (`frontend/index.html`).

## 5. Upload a statement

Use any file from:
- [`sample_data/`](sample_data/README.md) — original 10-user fixture.
- [`sample_data/testing_dataset/`](sample_data/testing_dataset/SUMMARY.md) —
  20-user fixture (clean/mixed/malicious mix); upload the individual
  `test_user_NN.csv` files, **not** `combined_2000_transactions.csv`, which
  is a multi-account bulk file not meant for direct upload.
- A real PDF bank statement works too, as long as it has a text layer
  (most bank-issued PDFs do). Scanned/image-only PDFs need the optional
  PaddleOCR dependency — see `backend/requirements.txt`.

Click **Analyze statement**.

## 6. (Optional) Enable the Gemini-powered features

Without any setup, you still get: transaction totals, balance analysis,
normal credit/debit ranges, recurring income, observed EMI/FOIR, rule-based
risk flags, and the rule-based credit-risk tier (LOW/MEDIUM/HIGH) with its
factors on the **Overview** tab's **Credit risk assessment** card — none of
this uses an LLM.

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
skip this step if you'd rather keep the statement fully local.

## 7. Run tests

```powershell
cd backend
..\.venv\Scripts\python.exe -m pip install pytest pytest-asyncio   # first time only
..\.venv\Scripts\python.exe -m pytest
```

Tests mock `GeminiService`'s responses, so no API key is needed for this
step.

## 8. Regenerate the 20-user test dataset (optional)

```powershell
.\.venv\Scripts\python.exe backend\scripts\generate_testing_dataset.py
```

Deterministic (seeded) — overwrites `sample_data/testing_dataset/` with
identical content.
