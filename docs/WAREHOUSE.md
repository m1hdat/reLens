# PostgreSQL warehouse and incremental ingestion

## Purpose and architecture

ReviewLens provides a reproducible local analytics pipeline for Vietnamese phone reviews. A consumer can inspect aspect/sentiment counts and trace an annotation to its source review. The benchmark is an immutable snapshot; incremental behavior is demonstrated using an explicitly synthetic source.

```mermaid
flowchart LR
    CSV[Immutable CSV + source manifest] --> Audit[Audit and validation]
    Audit --> JSONL[Versioned reviews and labels]
    JSONL --> Serving[Features / targets / annotation dashboard]
    JSONL --> Core[PostgreSQL core snapshot]
    Core --> Mart[SQL annotation marts]
    Core --> QA[Full-row and mart reconciliation]
    Synthetic[Synthetic JSON batches] --> Tx[Transactional batch loader]
    Tx --> Current[sim.review_current + history]
    Tx --> Ledger[Event ledger + batch audit + watermark]
    Tx --> Quarantine[Quarantine with raw payload and reason]
```

Python + PostgreSQL is sufficient for this corpus and makes transaction boundaries visible. Spark/Kafka would require a throughput or integration requirement that this dataset does not establish. File serving remains the dashboard's source; SQL marts are independently reconciled analytics outputs.

## Setup

Use Python 3.10+ and Docker Compose with PostgreSQL 17. Run from the project root in PowerShell:

```powershell
python -m pip install -r requirements-warehouse.txt
python scripts/setup_warehouse.py
docker compose --env-file .env.local -f infra/compose.yaml up -d --wait
python -X utf8 scripts/run_de_pipeline.py
```

`setup_warehouse.py` generates local credentials only when `.env.local` does not exist. The database binds to localhost port 15432. The Compose volume persists data. The DSN may instead be provided through `REVIEWLENS_DSN`; never put a real DSN in a report or commit. Schema changes are numbered files in `sql/`. The runner applies missing versions in order, one transaction each, and stops if an applied file was edited, a version is missing, or the database is newer than the code. Checksums ignore line endings, so Windows and Linux clones agree.

The benchmark commands require the locally supplied `Train.csv`, `Dev.csv`, `Test.csv`, `data-paper.pdf` and registered manifest under `data/`. Their redistribution rights remain unverified. Tests construct synthetic corpus fixtures and do not require these private files.

## Table grain and keys

| Table | One row represents | Key / rule |
|---|---|---|
| `core.dataset_snapshot` | Registered immutable source snapshot | `snapshot_id`; representation hash cannot silently change |
| `core.benchmark_review` | One source record in a split | `review_id`; unique snapshot + split + source index |
| `core.benchmark_label` | One annotated aspect of one review | `(review_id, aspect)`; FK to review and aspect |
| `ops.snapshot_load` | A successfully loaded ingestion build | `ingestion_build_id`; manifest hash records lineage |
| `sim.batch` | One committed synthetic batch | `(source_id, batch_id)`; same ID with different payload is rejected |
| `sim.event_ledger` | One accepted source event | `(source_id,event_id)` and unique source + sequence |
| `sim.review_current` | Latest version of one synthetic review | `(source_id,source_review_id)`; highest source version wins |
| `sim.review_history` | One source version of one review | source + review + version; detects version conflicts |
| `sim.quarantine` | One invalid record in a committed batch | source + batch + record number |
| `sim.watermark` | Highest accepted committed sequence observed | One per source; diagnostic high-water mark, not a contiguous checkpoint |
| `ml.model_version` | One registered model | `model_id`; linked to the snapshot it was trained on |
| `ml.prediction_run` | One scored split of one model | `(model_id, split)`; a payload hash separates a rerun from a conflict |
| `ml.prediction` | One aspect decision for one review | `(model_id, review_id, aspect)`; same sentiment rule as annotations |

`OTHERS` requires NULL sentiment; other aspects require Positive/Neutral/Negative. SQL enforces these constraints. Annotation counts have review-aspect grain; support percentages divide by reviews in the same snapshot and split. A review can have several aspects, so percentages do not need to sum to 100%.

## Batch contract and delivery semantics

Each input is a JSON array. Every record has exactly `event_id`, `event_sequence`, `source_review_id`, `source_version`, `comment`, `n_star`, `operation`. IDs use a restricted ASCII format; sequence/version are positive integers; rating is 1–5; comment is nonblank. Operation is `upsert` or `delete`. Delete events retain a comment/rating in this demo contract and create a tombstone; consumers of current active reviews must filter `is_deleted=false`.

- Replaying the same batch returns `REUSED`; JSON is canonicalized before hashing, so whitespace/key order are not identity differences. Reusing a batch ID for a different payload fails.
- Replaying an identical event in another batch increments `duplicate_events` without inserting a second event or history row.
- Event identity or sequence collisions with a different payload reject the entire batch. Invalid records and conflicting values for an existing source version go to quarantine.
- A larger source version updates current state. An older version is recorded as `stale`; the same version with identical values is `unchanged`. Lower event sequences are still processed, so late arrivals are not dropped by a watermark filter.
- Review changes, history, ledger, quarantine, batch audit and watermark share one database transaction. An exception rolls back all changes in that batch.
- Transaction-scoped advisory locks serialize loaders for the same source. Different sources have independent state. This is idempotent application over replayed batches; it is not a claim of end-to-end exactly-once delivery from an external broker.

For each committed batch:

`source_records = inserted + updated + stale + unchanged + duplicate_events + quarantined`.

The loader counts deletes as inserted/updated according to version behavior, rather than counting them twice. Failed transactions have no committed batch row. Correct quarantined records upstream and submit new event/version identities in a new batch; automatic quarantine reprocessing is not implemented.

## Reproducible incremental demo

The supplied examples contain no benchmark reviews:

```powershell
python -X utf8 scripts/ingest_incremental.py --source synthetic_portfolio --batch-id b1 --input examples/incremental/batch-001.json
python -X utf8 scripts/ingest_incremental.py --source synthetic_portfolio --batch-id b2 --input examples/incremental/batch-002.json
python -X utf8 scripts/ingest_incremental.py --source synthetic_portfolio --batch-id b2 --input examples/incremental/batch-002.json
```

Expected: first batch inserts 2; second batch has 1 stale event, 1 updated tombstone and 1 quarantined record; third invocation returns `REUSED`. Exit codes: 0 success, 2 committed with quarantine (including replay), 1 failure. The latest CLI report is `reports/incremental_latest.json`; `--report` overrides this location. Durable per-batch accounting and raw invalid records remain in SQL.

Inspect current state and batches:

```sql
SELECT source_review_id, source_version, is_deleted
FROM sim.review_current WHERE source_id='synthetic_portfolio'
ORDER BY source_review_id;
SELECT batch_id, source_records, result FROM sim.batch
WHERE source_id='synthetic_portfolio' ORDER BY batch_id;
SELECT reason, COUNT(*) FROM sim.quarantine
WHERE source_id='synthetic_portfolio' GROUP BY reason;
```

## Model predictions

```powershell
python -m pip install -r requirements-ml.txt
python -X utf8 -m relens.ml.batch --split Test
```

This scores a split with the current champion and stores 11 rows per review in one transaction. A rerun returns `REUSED`; different predictions under the same model ID fail. The command then compares true positives, false positives and false negatives in `mart.model_aspect_quality` with the Python evaluator and fails on any difference. Predictions never touch `core.benchmark_label`. See [ML.md](ML.md).

## Backup and restore drill

```powershell
python -X utf8 scripts/backup_restore.py
```

The drill dumps the database, restores the dump into a new `reviewlens_restore_<uuid>` database, compares row counts and content hashes of every table in `core`, `ops`, `sim` and `ml`, then drops that database. The dump and the source hashes read the same exported snapshot, so writers may continue meanwhile. It needs `CREATEDB` and `pg_dump`/`pg_restore` at least as new as the server; set `REVIEWLENS_PG_BIN` if they are not on `PATH`. The dump stays in `tmp/backups` and contains review text. The result is `reports/backup_restore_latest.json`.

This proves that a dump can be restored. It is not a backup schedule, off-site storage or point-in-time recovery.

## Operations and recovery

`run_de_pipeline.py` runs the existing file pipeline, loads the exact ingestion build ID it produced, then reconciles SQL. It stops after an upstream failure and records statuses, duration and lineage under `reports/de_runs/<run_id>/run.json`; `reports/de_latest.json` is the latest attempt. The original file-pipeline history remains separate. A quality failure can occur after a load has committed; consumers should require a successful quality stage before treating the run as validated.

```powershell
python -X utf8 scripts/warehouse_quality.py
python -X utf8 scripts/run_de_pipeline.py --recover-stale
```

Quality checks compare every review/label field to the verified ingestion bundle, registered counts, load-manifest lineage, annotation-count marts, support denominators/percentages and evidence row count. They use one read-only repeatable-read transaction. Exit 1 and `status=FAILED` signal failure. Upstream WARN remains visible even if SQL reconciliation passes; source quality has not magically become PASS.

| Symptom | Action and expected result |
|---|---|
| Database unavailable | Restore PostgreSQL and rerun; load reuses a verified snapshot instead of appending |
| Exception during snapshot COPY | Transaction rolls back reviews and labels together; rerun creates a complete snapshot |
| Failure during incremental batch | No partial batch or watermark is committed; replay the exact batch |
| Stale file-pipeline lock after process exit | Use `--recover-stale`; existing process-identity checks must allow recovery |
| Snapshot/manifest checksum mismatch | Stop and investigate source changes; do not rewrite the registered manifest |
| SQL contents corrupted | Quality and rerun fail; inspect corruption and restore a dump that passed the drill before retrying |
| Quarantine grows | Inspect reasons and source contract; correct the source and deliver new identities |

The entrypoint can be invoked by an external scheduler; no recurring task is installed. There is no external alert delivery, retention policy, HA, scheduled backup or production SLO yet. Recorded durations are individual local runs, not throughput benchmarks.

## Verification and CI

```powershell
python -X utf8 -m unittest discover -s tests -q
python -X utf8 scripts/verify_warehouse.py
```

The first command runs 69 tests without third-party packages. The second requires `requirements-warehouse.txt`, `requirements-ml.txt`, PostgreSQL client tools and a role with `CREATEDB`; it creates random `reviewlens_test_<uuid>` databases, runs 31 tests (15 warehouse, 3 orchestration, 8 migration and backup, 5 prediction), closes connections and drops only those databases. It never truncates the configured application database. If the process is forcibly killed, a disposable test database may remain; remove only the specific test database after checking its name and active sessions.

Coverage includes snapshot rollback/recovery, full-row reconciliation and corruption detection, replay, batch/event collisions, late/out-of-order arrivals, tombstones, quarantine, transactional watermark, two concurrent same-batch writers, migration order and drift, backup comparison, prediction reconciliation, SQL constraints, CLI exit codes and fail-fast orchestration. The Spark/SQL Server branch has a separate 8-test suite; see `docs/AZURE.md`.

`reports/warehouse_verification.json` records counts, timestamp, duration and code hashes; connection errors are redacted to error type/SQLSTATE. `.github/workflows/ci.yml` runs synthetic-fixture checks against PostgreSQL 17 and uploads this report. The [first hosted CI run](https://github.com/m1hdat/reLens/actions/runs/49055072904) passed on commit `f72ce192475d6052ddc34c371a889cc9d3d951c6`. See [Actions](https://github.com/m1hdat/reLens/actions/workflows/ci.yml) for later runs.

## Portfolio explanation

Problem: make aspect/sentiment annotations auditable and reusable without silent duplication or partial loads. Contribution: immutable source/build lineage, normalized SQL schema, quality gates, transactional incremental ingestion and recovery evidence. Trade-off: full-row verification and in-memory fixture comparison are simple and strong for 11k reviews; larger sources would need chunked/hash-partitioned reconciliation. Limitation: benchmark data is static, the incremental source is synthetic, and the system has not been deployed to production.
