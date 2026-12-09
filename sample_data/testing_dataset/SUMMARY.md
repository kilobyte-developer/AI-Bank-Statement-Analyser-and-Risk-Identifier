# 20-user testing dataset — summary

Synthetic data only. No real people, accounts, or financial records. Generated
deterministically by [`generate_testing_dataset.py`](../../backend/scripts/generate_testing_dataset.py)
(seed `20261209`) for manually and exploratorily testing the Bank Statement
Analyzer across a wider mix of profiles than the original 10-user
[`sample_data`](../README.md) fixture, which this does not replace or modify.

## Files

- `test_user_01.csv` … `test_user_20.csv` — one statement per user, 100
  transactions each, January–May 2025. Upload any one of these individually
  through the app (`/`) the same way as the original sample files.
- `combined_2000_transactions.csv` — all 20 users' rows concatenated
  sequentially (user 01's 100 rows, then user 02's, … then user 20's), 2000
  rows total. **Do not upload this one through the app** — the analyzer
  assumes a single account's continuous running balance, and this file's
  balance column resets/restarts at each user boundary, so uploading it as
  one statement would produce meaningless balance and risk results. It
  exists as a single bulk fixture for parser/throughput testing (e.g.
  confirming the CSV parser and column-detection logic handle 2000 rows
  without error) and for anyone building multi-account tooling later.

## How the numbers below were produced

Every figure in the table — recurring income, EMI, FOIR, risk flags — was
produced by actually running each `test_user_NN.csv` through the real
pipeline (`transaction_parser` → `balance_engine` / `income_engine` /
`emi_engine` / `risk_engine` / `foir_engine`), not predicted from the
generator's intent. A few profiles produced more (or fewer, or different)
risk flags than originally designed because the deterministic engines are
the ground truth; where that happened, the description below reflects what
was actually detected.

All 20 statements show `balance_status: PARTIAL` and a `null` average
balance — this is expected and matches the existing 10-user sample fixture:
a 5-month window doesn't meet the engine's full-period averaging bar, so the
app correctly marks it unverified rather than guessing.

## Category legend

- **CLEAN** — regular income, at most one ordinary EMI, zero risk flags.
- **MIXED** — plausible, mostly-legitimate activity with at most a couple of
  risk signals, or financial stress (high FOIR, thin buffer) without
  fraud-shaped patterns.
- **MALICIOUS** — multiple risk flags and/or patterns associated with
  default, structuring, or fund layering. "Malicious" labels the *test
  scenario's shape*, not a real accusation — the app itself never labels
  anything this way; it only reports evidence-based observations (see
  `README.md` and the app's own disclaimers).

## User-by-user results

| User | Category | Recurring income/mo | EMI/mo | FOIR | Risk flags (count) | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| 01 | CLEAN | ₹70,000 | ₹20,000 | 28.6% | none | Salary + one home loan EMI + rent. No risk flags at all — baseline clean profile. |
| 02 | CLEAN | ₹54,000 | not established | 0% | none | Recurring freelance/business invoice income, no loan detected, no flags. |
| 03 | CLEAN | ₹61,000 | ₹9,800 | 16.1% | none | Government-style salary + one car loan EMI, low FOIR, no flags. |
| 04 | CLEAN | ₹48,000 | not established | 0% | none | Recurring client-payment income, no loan, no flags. |
| 05 | CLEAN | income not established* | not established | n/a | none | Pension-style credit; income engine didn't classify "pension credit treasury" into a recognized source type, so `recurring_monthly_income` is correctly `null` even though the credits are in fact regular — a good edge case for testing how the UI presents an "income not established" clean account. |
| 06 | MIXED | ₹56,000 | ₹13,500 | 24.1% | **EMI_BOUNCE** ×1 | Otherwise-normal salary/EMI account with a single missed EMI narration in month 2 — a one-off stumble, not a pattern. |
| 07 | MIXED | ₹58,000 | ₹15,200 | 26.2% | **CASH_DEPOSIT_PATTERN** ×1 | A single unusually large "family gift" cash credit in month 3; flagged for its cash-deposit narration. It did not trigger `SUDDEN_DEPOSIT` because it's still smaller than this user's own high recurring salary. |
| 08 | MIXED | income not established | not established | n/a | **NEGATIVE_BALANCE** ×4, **LOW_BALANCE** ×1 | Irregular project-based credits with no recognized recurring income or loan; expenses outpace credits enough to dip below zero on 4 days. Financial-stress profile without any fraud-shaped signal. |
| 09 | MIXED | ₹49,000 | ₹10,200 | 20.8% | none | Salary + EMI, fully recognized, zero flags — included as a "mixed" case that actually reads clean on the day, to test that the UI doesn't over-flag normal accounts. |
| 10 | MIXED | ₹51,000 | ₹14,000 | 27.5% | none | Includes same-day own-account transfers in/out (self-transfer pattern); correctly excluded from income by the engine and produced no flags. |
| 11 | MIXED | ₹64,000 | ₹17,500 | 27.3% | **SUDDEN_WITHDRAWAL** ×1, **RAPID_MONEY_MOVEMENT** ×1 | One month includes a one-off "vehicle sale" credit immediately followed by a large transfer out — a plausible real-world explanation, but it still trips the rapid-movement and sudden-withdrawal rules, a good "explainable false positive" test case. |
| 12 | MIXED | ₹60,000 | ₹50,300 | 83.8% | **NEGATIVE_BALANCE** ×16, **LOW_BALANCE** ×1 | Three stacked EMIs against one salary; FOIR near 84% and negative balance on 16 days reflect genuine over-leverage, not fraud — a "financially stressed but not malicious" test case. |
| 13 | MALICIOUS | income not established | not established | n/a | **CASH_DEPOSIT_PATTERN** ×20 | No salary at all — every single credit is a sub-₹10,000 cash counter deposit, 4 times a month for 5 months. Classic structuring/smurfing shape; every one of the 20 cash deposits is individually flagged. |
| 14 | MALICIOUS | ₹53,000 | ₹16,500 | 31.1% | **EMI_BOUNCE** ×7, **REPEATED_FAILED_PAYMENTS** ×1 | Salaried, but the home loan bounces almost every month — a clear repeat-default pattern. |
| 15 | MALICIOUS | ₹45,000 | not established | 0% | **CASH_DEPOSIT_PATTERN** ×15, **SUDDEN_WITHDRAWAL** ×15, **RAPID_MONEY_MOVEMENT** ×15 (45 total) | Three large cash-deposit-then-rapid-transfer-out cycles every month — a textbook layering/fund-passthrough shape. The single most heavily-flagged "pure risk" profile by flag count. |
| 16 | MALICIOUS | income not established | ₹6,500 | n/a | **NEGATIVE_BALANCE** ×98, **EMI_BOUNCE** ×5, **LOW_BALANCE** ×1, **REPEATED_FAILED_PAYMENTS** ×1 (105 total) | Opening balance of only ₹4,000 against rent + a loan far exceeding thin gig income — runs negative on 98 of ~148 observed days. The most severe pure-distress profile in the set. |
| 17 | MALICIOUS | ₹47,000 | ₹19,500 | 41.5% | **CHEQUE_RETURN** ×8, **REPEATED_FAILED_PAYMENTS** ×1 | Repeated bounced cheques across almost every month — clear chronic-default shape distinct from EMI-specific bounces. |
| 18 | MALICIOUS | ₹50,000 | ₹23,300 | 46.6% | **CASH_DEPOSIT_PATTERN** ×11, **EMI_BOUNCE** ×1, **SUDDEN_DEPOSIT** ×1, **SUDDEN_WITHDRAWAL** ×1, **RAPID_MONEY_MOVEMENT** ×1 (15 total) | Salaried with two EMIs, but layered with recurring small structured cash deposits plus one EMI bounce and one large deposit/transfer-out cycle — several independent risk shapes stacked on an otherwise-plausible account. |
| 19 | MALICIOUS | ₹42,000 | ₹36,700 | 87.4% | **NEGATIVE_BALANCE** ×56, **EMI_BOUNCE** ×1, **LOW_BALANCE** ×1 (58 total) | Three EMIs against modest salary push FOIR to 87%; runs negative on 56 days — severe over-leverage with a bounce on top. |
| 20 | MALICIOUS | ₹8,000 | ₹15,500 | 193.8% | **NEGATIVE_BALANCE** ×96, **EMI_BOUNCE** ×5, **CHEQUE_RETURN** ×5, **CASH_DEPOSIT_PATTERN** ×5, **SUDDEN_WITHDRAWAL** ×5, **RAPID_MONEY_MOVEMENT** ×5, **LOW_BALANCE** ×1, **REPEATED_FAILED_PAYMENTS** ×1 (123 total) | Deliberately the worst case: every risk-engine flag type fires at least once, FOIR exceeds 193% (EMI alone exceeds income), and the account runs negative on 96 days. The dataset's maximum-severity profile — use it to confirm the UI and report can handle a statement that trips every detector at once. |

\* "income not established" means the income engine correctly returned
`null` for `recurring_monthly_income` because the credits didn't match one
of its recognized source patterns closely enough, not that the account had
no regular credits.

## Regenerating

From the repository root:

```powershell
.\.venv\Scripts\python.exe backend\scripts\generate_testing_dataset.py
```

This is deterministic (seeded) and will overwrite the files in this folder
with identical content.
