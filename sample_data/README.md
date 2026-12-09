# Synthetic statement dataset

This folder contains 10 separate, generated CSV statements: 100 transactions for
each synthetic user, 1,000 transactions total. No real people, bank accounts, or
financial records are used. Each file covers January through May 2025 and can be
uploaded on its own to the local Bank Statement Analyzer.

| File | Scenario |
| --- | --- |
| `synthetic_user_01.csv` | Regular salary and one monthly home loan |
| `synthetic_user_02.csv` | Recurring business invoices and a business loan |
| `synthetic_user_03.csv` | Irregular, one-off credits |
| `synthetic_user_04.csv` | Salary, EMI, returned NACH, and cheque return |
| `synthetic_user_05.csv` | Salary, small refunds, large deposit, rapid outgoing transfer |
| `synthetic_user_06.csv` | Recurring expenses with repeated low-balance days |
| `synthetic_user_07.csv` | Salary and two recurring loan payments |
| `synthetic_user_08.csv` | Internal transfers, which should not count as income |
| `synthetic_user_09.csv` | Repeated cash deposits |
| `synthetic_user_10.csv` | Low starting balance and overdraft/negative balances |

To regenerate the files deterministically, run from the repository root:

```powershell
python backend\scripts\generate_synthetic_dataset.py
```

All records are synthetic test data; the scenario labels are intended for parser
and engine testing, not as conclusions about an actual account holder.
