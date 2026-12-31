# Verification

The repository tracks source code, test fixtures and documentation. Runtime reports,
local work notes and generated datasets are excluded from Git. CI publishes its JSON
verification reports as downloadable artifacts on the corresponding workflow run.

## Automated checks

| Suite | Tests | What it checks |
|---|---:|---|
| Core, `tests/` | 69 | Source audit, validation, ingestion, serving, dashboard, file recovery, folder permissions and Azure contracts |
| PostgreSQL, `tests/integration/` | 31 | 15 warehouse, 3 orchestration, 8 migration and backup, 5 prediction tests on a real database |
| ML, `tests/ml/` | 29 | Text rules, metrics, reproducible training, registry, promotion gate, rollback, drift and the PhoBERT comparison |
| AI, `tests/ai/` | 35 | Citation checks, search, index integrity, HTTP API, MCP over stdio and the Claude SDK against a local stub |
| Spark / SQL Server, `tests/azure/` | 8 | Parquet parity and reuse, split isolation, rollback, corruption, constraints, migration drift and concurrent writers |

These are 172 tests in five suites, not one integration run. They use synthetic fixtures and
disposable databases, never the private corpus. AI tests replace the embedding model with a
hashing stand-in, so they need no download; retrieval quality is measured separately, as
described in [AI.md](AI.md#evaluation). Two ML tests run the PhoBERT training code with
tiny models. They are skipped where PyTorch is missing, as in CI. Training the real PhoBERT is not
covered by any test; it ran once with the current recipe, on Kaggle on 2026-12-31, and the
result is in [ML.md](ML.md#comparison-with-phobert).

```powershell
python -X utf8 -m unittest discover -s tests -q
python -X utf8 scripts/verify_warehouse.py                     # see WAREHOUSE.md for setup
python -X utf8 -m unittest discover -s tests/ml -q              # requirements-ml.txt
python -X utf8 -m unittest discover -s tests/ai -q              # requirements-ai.txt
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml run --rm --no-deps runner python scripts/verify_azure_local.py
```

PostgreSQL evidence is written to `reports/warehouse_verification.json`, Spark/SQL Server
evidence to `tmp/azure/verification.json`. Both include test counts and code hashes.

## What was last run where

| Check | Local run | Hosted CI |
|---|---|---|
| Core | 2026-12-31, Windows, Python 3.11; 2026-12-29, Python 3.14 | Workflow updated; see the [run](https://github.com/m1hdat/reLens/actions/workflows/ci.yml) for each revision |
| PostgreSQL | 2026-12-29, PostgreSQL 18.6 | Workflow updated, PostgreSQL 17 |
| ML and AI | 2026-12-31, Windows, Python 3.11 | New job |
| API container image | Not built locally | New job builds it and calls the API |
| Spark / SQL Server | 2026-12-15; not rerun after the 2026-12-29 changes | [Separate workflow](https://github.com/m1hdat/reLens/actions/workflows/azure-local.yml) |

Check the status of a CI run before treating that revision as verified on a hosted machine.

## Local corpus checks

The registered local snapshot contains **11,122 reviews and 36,368 annotations** across
the original Train/Dev/Test splits. Local PostgreSQL checks reconcile stored reviews,
labels, load lineage and SQL marts against the verified ingestion bundle.

The local PySpark 3.5.8 / SQL Server 2022 run checks Parquet feature/target parity with
the Python reference, reconciles the SQL projection and annotation mart, and reuses the
same build on rerun. Corpus run reports are generated locally rather than bundled with
the source distribution. The reproducible public demo uses original synthetic fixtures.

The source audit remains **WARN**. These checks establish structural consistency and
reproducibility for the registered snapshot, not a leakage-free benchmark, representative
market data or model accuracy. Model results are in [ML.md](ML.md).

The backup drill was run on the real corpus on 2026-12-29: every table in the restored
database had the same row count and content hash as the source.

## Unverified scope

- Azure Data Factory deployment and Databricks cloud execution.
- Production operation, external incremental feeds and installed scheduling/alerting.
- Distributed-scale performance, availability guarantees and API load.
- Answer quality with Claude; no paid call has been made.

[`images/architecture.png`](images/architecture.png) shows the data layer. Its editable
source is [`images/architecture.mmd`](images/architecture.mmd).
