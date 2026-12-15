# Verification

The repository tracks source code, test fixtures and documentation. Runtime reports,
local work notes and generated datasets are excluded from Git. CI publishes its JSON
verification reports as downloadable artifacts on the corresponding workflow run.

## Automated checks

| Suite | Tests | What it checks | CI |
|---|---:|---|---|
| Python | 67 | Source audit, validation, ingestion, serving, dashboard, file recovery and Azure input/config contracts | [Data pipeline checks](https://github.com/m1hdat/reLens/actions/workflows/ci.yml) |
| PostgreSQL | 18 | 15 real database tests plus 3 orchestration tests: rollback, replay, collisions, late data, quarantine, lineage, constraints and concurrency | [Data pipeline checks](https://github.com/m1hdat/reLens/actions/workflows/ci.yml) |
| Spark / SQL Server | 8 | Parquet parity/reuse, split isolation, transaction rollback, corruption, constraints, migration drift and concurrent writers | [Azure stack local checks](https://github.com/m1hdat/reLens/actions/workflows/azure-local.yml) |

These are **93 tests across three suites**, not one 93-test integration run. Database
checks use isolated test databases and synthetic fixtures, without the private corpus.
Test source is under `tests/`, `tests/integration/` and `tests/azure/`.

After the setup in the [warehouse runbook](WAREHOUSE.md) and [Spark guide](AZURE.md),
run from the repository root:

```powershell
python -X utf8 -m unittest discover -s tests -q
python -X utf8 scripts/verify_warehouse.py
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml run --rm --no-deps runner python scripts/verify_azure_local.py
```

PostgreSQL evidence is generated at `reports/warehouse_verification.json`; Spark/SQL
Server evidence is generated at `tmp/azure/verification.json`. Reports include test
counts and code fingerprints. Check each CI run's status and artifact before treating
that specific revision as verified on a hosted runner.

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
market data or model accuracy.

## Unverified scope

- Azure Data Factory deployment and Databricks cloud execution.
- Production operation, external incremental feeds and installed scheduling/alerting.
- Distributed-scale performance, availability guarantees and trained-model results.

The PNG in the README presents the local architecture. Its editable diagram source is
[`images/architecture.mmd`](images/architecture.mmd).
