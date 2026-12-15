# reLens

**Auditable data pipelines for Vietnamese product reviews.**

Turn review annotations into traceable SQL analytics and ML-ready datasets, with safe reruns and checks for partial loads, late events and corrupted data.

**11,122 reviews · 36,368 annotations · 93 automated checks across three suites**

Python · SQL · PySpark · PostgreSQL · SQL Server · Parquet · Docker · GitHub Actions

## Architecture

```mermaid
flowchart LR
    Source["CSV + manifest"] --> Bundle["Validate + version<br/>Reviews / annotations"]
    Bundle --> PG["PostgreSQL<br/>Snapshot + SQL marts"]
    Bundle --> Serving["File serving"] --> UI["Annotation dashboard"]
    Bundle --> Spark["PySpark<br/>Parquet features + targets"]
    Spark --> MSSQL["SQL Server<br/>Load + reconciliation"]
    Events["Synthetic batches"] --> State["PostgreSQL<br/>Dedupe + versions<br/>History + quarantine"]
    classDef default fill:#f5f8ff,stroke:#3661d8,color:#14243e
    classDef source fill:#ecfdf5,stroke:#168c76,color:#153c33
    class Source,Events source
```

**Cloud handoff:** two Databricks notebooks and an ADF pipeline template share the local Spark/SQL Server modules. ADF runs the SQL step only after transformation succeeds and passes its exact build path. **Cloud execution is not yet verified.**

## Engineering focus

- **Traceability:** source hashes, immutable builds, explicit build IDs and normalized review/aspect keys.
- **Safe ingestion:** transactional writes, replay deduplication, version-aware late arrivals, tombstones and quarantine.
- **Correctness:** full-row SQL reconciliation, analytics checks and PySpark output parity with the Python reference. Training outputs preserve source splits; absent sentiment stays distinct from Neutral.

## Dashboard preview

![ReviewLens annotation dashboard with aspect counts and sentiment distribution](docs/images/dashboard-overview.png)

*Actual local dashboard, showing the Train split. Charts describe dataset annotations, not model predictions or current market activity.*

## Run locally

Start with the **synthetic demo**; no private dataset or Azure account is needed. Requires Python 3.10+ and Docker Desktop with Linux containers. Java and Spark run inside Docker.

```powershell
git clone https://github.com/m1hdat/reLens.git
cd reLens
python scripts/setup_azure_local.py
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml build runner
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml up -d --wait sqlserver
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml run --rm --no-deps runner
```

Run the last command again: both transformation and SQL load should return `REUSED`. Reports are under `tmp/azure/`. Setup generates local credentials without displaying them.

For PostgreSQL, incremental event examples and the original dashboard, follow the [warehouse runbook](docs/WAREHOUSE.md). The dashboard requires the authorized matching corpus; that corpus is not redistributed.

## Verification

| Suite | Checks | Scope |
|---|---:|---|
| Python | 67 | Audit, validation, ingestion, serving, dashboard, recovery and Azure contracts |
| PostgreSQL | 18 | 15 real database tests + 3 orchestration tests |
| Spark + SQL Server | 8 | Parquet parity, split isolation, rollback, reuse, corruption, constraints, migration drift and concurrent writers |

[PostgreSQL evidence](reports/warehouse_verification.json) · [Spark/SQL Server evidence](reports/azure_local_verification.json) · [CI runs](https://github.com/m1hdat/reLens/actions)

The [registered-corpus run and rerun](reports/azure_corpus_verification.json) reconcile **11,122 reviews / 36,368 annotations** on local Spark and SQL Server; both stages reuse the same build on rerun. [PostgreSQL corpus reconciliation](reports/warehouse_quality_latest.json) also passes.

Reproduction commands: [core tests](docs/WAREHOUSE.md#verification-and-ci) · [Spark/SQL Server tests](docs/AZURE.md#run-locally-from-powershell).

## Scope and limits

The benchmark is static; incremental events are synthetic. This is locally verified engineering, with no production deployment, external stream or installed scheduler. Spark performance at distributed scale and ADF/Databricks cloud operation remain unproven. No trained model or project-owned F1 is claimed.

The source audit remains **WARN**, including provenance gaps and cross-split duplicate candidates. Structural validation does not establish a leakage-free ML benchmark. Raw corpus, generated review data and credentials stay out of Git.

## Documentation

[Azure extension](docs/AZURE.md) · [Warehouse and recovery](docs/WAREHOUSE.md) · [Data contract](docs/DATA_CONTRACT.md) · [Dataset audit](docs/DATASET.md) · [Progress](PROGRESS.md) · [Portfolio evidence](docs/PORTFOLIO.md)
