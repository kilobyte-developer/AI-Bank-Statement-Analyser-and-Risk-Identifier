# Dataset evaluation guide

These are optional, externally hosted research datasets. Review each dataset's current
license, terms, privacy constraints, and intended use before downloading or using any
records. The application never downloads datasets during startup.

Suggested references:

- [AgamiAI Indian Bank Statements](https://huggingface.co/datasets/AgamiAI/Indian-Bank-Statements)
- [Indian Transaction Categorization Synthetic](https://huggingface.co/datasets/Karthik-Eswar/indian-transaction-categorization-synthetic)
- [Bankstatemently Benchmark](https://huggingface.co/datasets/Bankstatemently/bank-statement-parsing-benchmark)
- [IBM AMLSim](https://github.com/IBM/AMLSim)

For local evaluation, convert a permitted sample to a supported PDF, CSV, or XLSX file
and run `python scripts/evaluate_statement.py <path>` or
`python scripts/import_dataset.py <path>`. The importer writes a normalized transaction
CSV next to the input file (or to `--output <path>`); the evaluator reports extraction
counts and date coverage only. Neither script uploads data or sends it to an LLM. Keep
downloaded statements and derived PII out of source control. Input files need standard
date, narration, and debit/credit or amount/direction columns for reliable parsing.
