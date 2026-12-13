# reLens

**An auditable data engineering pipeline for Vietnamese product reviews.**

reLens turns a static review dataset into versioned data products and a normalized PostgreSQL warehouse. It combines source fingerprinting, validation, idempotent loads, SQL reconciliation and an annotation dashboard. A separate synthetic source demonstrates incremental ingestion under replay, late arrivals and failures.

The verified local snapshot contains **11,122 reviews and 36,368 aspect annotations**. The project is also called **ReviewLens VN** in the dashboard and existing documentation.

[Architecture and operations](docs/WAREHOUSE.md) · [Data contract](docs/DATA_CONTRACT.md) · [CI runs](https://github.com/m1hdat/reLens/actions/workflows/ci.yml)

## Engineering capabilities

| Concern | Implementation |
|---|---|
| Reproducibility | Source hashes, immutable builds and explicit build IDs between stages |
| Data modeling | Separate review and review-aspect tables, keys, foreign keys and SQL constraints |
| Quality gates | Schema/label audit, strict validation, opt-in quarantine and source-count accounting |
| Safe reruns | Verified snapshot reuse; batch/event identities prevent duplicate writes |
| Incremental changes | Version-aware upserts, late-arrival handling, tombstones and raw-payload quarantine |
| Recovery | Atomic PostgreSQL transactions, advisory locks, process-aware file lock recovery and run history |
| Analytics correctness | Full review/label reconciliation, annotation marts and review-based support denominators |
| Verification | 80 automated tests across two suites, including 15 real PostgreSQL tests |

**Stack:** Python, PostgreSQL 17, SQL, Docker Compose, GitHub Actions; HTML/CSS/JavaScript for the dashboard. The file pipeline and dashboard use the Python standard library. Warehouse commands add `psycopg`.

## Architecture

```mermaid
flowchart LR
    Source[Immutable CSV + manifest] --> Audit[Audit and validation]
    Audit --> Ingest[Versioned reviews and labels]
    Ingest --> Serving[Serving artifacts]
    Serving --> Dashboard[Annotation dashboard]
    Ingest --> Core[PostgreSQL core]
    Core --> Marts[SQL analytics marts]
    Core --> Quality[Full-row and mart reconciliation]
    Synthetic[Synthetic JSON batches] --> Loader[Transactional incremental loader]
    Loader --> State[Current state + history]
    Loader --> Ops[Event ledger + batch audit + watermark]
    Loader --> Quarantine[Quarantine]
```

Benchmark and synthetic data live in separate schemas. The dashboard reads verified file-serving artifacts. Its labels are **dataset annotations**, not model predictions.

## Quick start: no private dataset required

Prerequisites: Python 3.10+, Docker with Compose, and Git. Run in PowerShell:

```powershell
git clone https://github.com/m1hdat/reLens.git
cd reLens
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-warehouse.txt

python scripts/setup_warehouse.py
docker compose --env-file .env.local -f infra/compose.yaml up -d --wait

python -X utf8 -m unittest discover -s tests -q
python -X utf8 scripts/verify_warehouse.py
```

On Linux/macOS, activate the environment with `source .venv/bin/activate`; the remaining Python and Docker commands are the same.

`setup_warehouse.py` generates credentials without printing them. PostgreSQL binds to `127.0.0.1:15432` and persists data in a Docker volume. `.env.local` is excluded from Git.

Verification creates a random test database, runs the integration suite and removes that database. The PostgreSQL role needs `CREATEDB`. It does not reset the application database.

### Incremental demo

```powershell
python -X utf8 scripts/ingest_incremental.py --source synthetic_portfolio --batch-id b1 --input examples/incremental/batch-001.json
python -X utf8 scripts/ingest_incremental.py --source synthetic_portfolio --batch-id b2 --input examples/incremental/batch-002.json
python -X utf8 scripts/ingest_incremental.py --source synthetic_portfolio --batch-id b2 --input examples/incremental/batch-002.json
```

Expected on a new demo source:

| Invocation | Result |
|---|---|
| Batch `b1` | Two reviews inserted; exit 0 |
| Batch `b2` | One stale event, one updated tombstone, one quarantined record; exit 2 |
| Replay `b2` | `REUSED`, with the original quarantine count; exit 2 |

Exit 2 means the transaction committed with quarantine. Exit 1 means failure. Batch accounting is stored in `sim.batch`; invalid payloads and reasons are stored in `sim.quarantine`.

```sql
SELECT source_review_id, source_version, is_deleted
FROM sim.review_current
WHERE source_id = 'synthetic_portfolio'
ORDER BY source_review_id;
```

### Delivery and ordering rules

- The same batch ID and canonical payload are reusable; different payloads under the same ID are rejected.
- Identical events delivered in another batch are counted without another event write.
- A newer source version wins. Older versions cannot overwrite current state.
- Lower event sequences are still processed. The watermark is the highest committed sequence observed, not a filter or contiguous checkpoint.
- Current state, history, ledger, quarantine, batch audit and watermark share one transaction.
- Transaction-scoped advisory locks serialize writers for the same source.

This is idempotent batch application, without a claim of end-to-end exactly-once delivery from an external system.

## Benchmark pipeline and dashboard

The original corpus is not redistributed because its upstream release and redistribution rights remain unverified. With authorized access to the matching snapshot, place `Train.csv`, `Dev.csv`, `Test.csv` and `data-paper.pdf` in `data/`. The committed `data/source_manifest.json` identifies the expected files. Do not rewrite it to disguise a different source as the registered snapshot.

```powershell
python -X utf8 scripts/run_de_pipeline.py
python -X utf8 dashboard/server.py
```

Open **http://127.0.0.1:8765**. The dashboard provides annotation summaries, search/filtering, source evidence, quality findings and file-pipeline history. Restart it after generating a new serving build.

The DE entrypoint runs **audit → ingestion → serving → PostgreSQL load → SQL reconciliation**, passing the exact ingestion build ID into database stages. Upstream failure prevents dependent stages from running. The verified local snapshot completes with `SUCCESS_WITH_WARNINGS`: SQL reconciliation passes while upstream warnings remain visible.

For file-only execution, use `python -X utf8 scripts/run_pipeline.py`. See the [warehouse runbook](docs/WAREHOUSE.md) and [file-pipeline recovery guide](docs/PIPELINE.md).

## Verification and evidence

| Check | Verified scope |
|---|---|
| 62 existing tests | Audit, ingestion, validation, serving, dashboard API and file-pipeline recovery |
| 15 PostgreSQL tests | Rollback/recovery, corruption, lineage, replay, collisions, late data, tombstones, quarantine, concurrency, migration drift, SQL constraints and CLI exit codes |
| 3 orchestration tests | Fail-fast behavior, explicit build propagation and failed-run reporting |
| Real-corpus SQL reconciliation | Every review/label field, load lineage, annotation counts and support denominators |
| Corpus-free local copy | Both test commands pass without raw corpus, generated data or `.env` files; installed dependencies and local PostgreSQL are reused |

The [CI workflow](.github/workflows/ci.yml) runs both suites with synthetic fixtures and PostgreSQL 17, then uploads a verification report. See [Actions](https://github.com/m1hdat/reLens/actions/workflows/ci.yml) for hosted execution results.

Selected local evidence:

- [Warehouse tests and code fingerprints](reports/warehouse_verification.json)
- [Real-corpus SQL reconciliation](reports/warehouse_quality_latest.json)
- [End-to-end DE run](reports/de_latest.json)
- [Corpus-free portability check](reports/portable_verification.json)

Reports containing review excerpts, raw corpus, generated data and credentials are excluded from publication. Additional audit/run-history artifacts are generated locally. Runtime measurements represent individual local observations, not throughput benchmarks.

## Repository map

```text
scripts/             Audit, ingestion, serving, orchestration and warehouse commands
sql/                 PostgreSQL schema, constraints and analytics views
tests/               File-pipeline and dashboard tests
tests/integration/   PostgreSQL and DE orchestration tests
examples/incremental Synthetic batches for replay and late-arrival demos
infra/               Local PostgreSQL Compose service
dashboard/           Read-only annotation API and interface
docs/                Contracts, architecture and operational guides
reports/             Selected evidence; further reports are generated locally
data/                Source manifest; raw corpus is local-only
.github/workflows/   CI using synthetic fixtures and PostgreSQL
```

## Design choices and limits

Python and PostgreSQL meet the needs of this 11k-review corpus while keeping transaction behavior inspectable. Full-row comparison is practical here; larger sources would require chunked or partitioned reconciliation. Normalized review/aspect tables preserve the one-to-many annotation grain.

The benchmark is static; incremental events are synthetic. There is no production deployment, real external stream, installed scheduler, external alerting, backup/restore drill or availability SLO. Quarantine correction requires source correction and new identities. No trained model or project-owned F1 result is claimed.

The source audit retains 12 warning groups, including provenance gaps, relative timestamps and cross-split duplicate candidates. Structural validation and SQL reconciliation do not establish a leakage-free ML benchmark.

## Documentation

- [Warehouse design and recovery](docs/WAREHOUSE.md)
- [Dataset audit and limitations](docs/DATASET.md)
- [Validation and quarantine](docs/VALIDATION.md)
- [Serving contract](docs/SERVING.md)
- [Dashboard guide](docs/DASHBOARD.md)
- [Implementation progress](PROGRESS.md)
- [Portfolio wording and interview evidence](docs/PORTFOLIO.md)
