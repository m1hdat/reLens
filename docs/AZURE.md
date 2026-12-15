# Azure-oriented pipeline: local Spark, Databricks, ADF and SQL Server

## Purpose and evidence boundary

This extension ports one bounded data product to the stack used by an Azure Data Engineer:
review/aspect records become split-specific Parquet feature/target datasets, then an
auditable SQL Server snapshot and annotation mart. The original PostgreSQL pipeline and
dashboard remain independent.

```mermaid
flowchart LR
    Input[Hash-checked JSONL input bundle] --> Spark[PySpark transformation]
    Spark --> Parquet[Versioned Parquet features and targets]
    Parquet --> Parity[Parity with existing Python serving contract]
    Parity --> SQL[Transactional SQL Server load]
    SQL --> Quality[Full-row and SQL mart reconciliation]
    ADF[ADF pipeline template] -. orchestrates on Azure .-> DBR[Two Databricks notebooks]
    DBR -. share the same modules .-> Spark
    DBR -. load and verify .-> SQL
```

Local Docker runs execute **real PySpark and SQL Server**. They do not emulate ADF or
prove deployment to Databricks. The ADF ARM template and notebooks are prepared for a
future cloud validation. No subscription, workspace, paid service or schedule is created
by the local setup.

## Run locally from PowerShell

Requirements: Python 3.10+ for setup, Docker Desktop using Linux containers, and enough
Docker memory for SQL Server (at least 2 GB) plus a local Spark driver. Java and PySpark
are installed inside the runner image; they are not required on Windows. The initial
build downloads the SQL Server image and Spark distribution.

```powershell
cd D:\24tn-fitus\project\review-lens
python -X utf8 scripts/setup_azure_local.py
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml build runner
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml up -d --wait sqlserver
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml run --rm --no-deps runner
```

The setup creates `.env.azure.local` only when absent and never displays its password.
It does not change `.env.local`. SQL Server Developer edition is for development/testing.
It uses its own volume and localhost port `11433`; PostgreSQL still uses `15432`.
The default input is the committed, original synthetic fixture under `examples/azure/input`.
No raw benchmark data is needed or redistributed.

Run the final command a second time. Both `transform.action` and `sqlserver.action`
should be `REUSED`. Reuse verifies bytes, decoded Parquet semantics, SQL rows and lineage;
it does not append another copy. `tmp/azure/local_run.json` is the latest run report,
not a throughput benchmark. Run history is under `tmp/azure/runs/<run_id>.json` and
output is under `tmp/azure/builds/<build_id>/`. Failed reports identify the stage and
stack locations without including driver messages or credentials.

```powershell
python -X utf8 -m unittest discover -s tests -q
python -X utf8 scripts/check_azure_assets.py
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml run --rm --no-deps runner python scripts/verify_azure_local.py
```

The Azure integration suite creates a random `reviewlens_azure_test_<uuid>` database,
checks its name before cleanup and drops only that test database. It covers Parquet
parity/reuse, split isolation, transaction rollback/recovery, SQL corruption, SQL
constraints, migration checksum drift, concurrent same-build writers and artifact corruption. Evidence is written
to `tmp/azure/verification.json`. The separate GitHub Actions workflow prepares these
checks; hosted execution must be checked separately after publication.

Selected safe evidence is also published in `reports/azure_local_verification.json`
(integration checks) and `reports/azure_corpus_verification.json` (registered-corpus run).
These reports contain counts, versions, fingerprints and lineage rather than review text.

Stop this stack when finished (data remains in its named volume):

```powershell
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml down
```

## Use the existing verified corpus locally

The exporter calls the existing `load_ingestion` verifier before making a portable bundle.
It checks source files, registered manifest, record identities and annotation integrity.
It refuses to overwrite an export directory. Choose a fresh output directory if needed.

```powershell
python -X utf8 scripts/azure_contract.py --ingestion-build 27d71b17b9a099ea6a918cf9d0fb04cf9e5d50bf4415d86a45074d15155e76bd --output tmp/azure/benchmark-input
docker compose --env-file .env.azure.local -f infra/compose.azure-local.yaml run --rm --no-deps runner python scripts/run_azure_local.py --input /workspace/tmp/azure/benchmark-input
```

Exported corpus and generated artifacts remain local under ignored `tmp/`. Do not upload
the benchmark to cloud storage until its permitted use and redistribution are resolved.
Use the synthetic fixture for the future cloud demonstration.

## Data contract and design decisions

- `input_manifest.json` hashes both JSONL files and carries source kind/snapshot/build lineage.
  The exporter verifies the original source; a remote consumer verifies the exported bundle.
- `review_id` is a join key; `comment` is the only model feature. Rating, raw annotation,
  sentiment and split are not placed in the feature file. Train/Dev/Test stay separate.
- Targets retain the existing 11-aspect detection map and 10-aspect sentiment/mask maps.
  Missing sentiment is NULL with mask 0; Neutral is a real class; OTHERS has no sentiment.
- PySpark uses explicit schemas and DataFrame joins/aggregations. Parquet output is decoded
  and compared to the existing Python `make_views` implementation, ignoring row/map order.
- A build ID fingerprints the input manifest, transformation/loader code and SQL schema.
  Finished builds are immutable. Partial staging output is not a published build.
  Publication via filesystem rename is verified locally; atomic rename on a cloud Volume
  is not claimed. Readers require a complete manifest and all file hashes to pass.
- SQL tables have grain `build`, `(build, review)` and `(build, review, aspect)`. Keys,
  foreign keys and checks enforce the label contract. `rl.aspect_counts` groups annotations
  by build, source split, aspect and sentiment.
  The SQL review projection stores ID, split and comment; source metadata stays in the
  hash-checked bundle. Full-row SQL reconciliation compares every stored column.
  Migration 1 is checksum-protected; applied schema files must not be rewritten.
- A transaction-scoped `sp_getapplock` serializes loaders for one build. All snapshot rows,
  build metadata and full-row/mart verification share one transaction. Reruns verify existing
  contents instead of overwriting corrupted data.
- Parquet bytes can differ across fresh Spark materializations of the same logical recipe.
  SQL reuse requires the exact published artifact manifest, not merely equal row counts.
  Preserve finished artifacts rather than deleting and regenerating them under the same ID.

## Databricks notebooks

The source notebooks are `azure/databricks/01_training.py` and `02_sqlserver.py`.
Use a runtime with compatible Spark 3.5/Python support and Unity Catalog Volumes.
Do **not** install the local `pyspark` package into Databricks; its runtime supplies Spark.
Install `pymssql==2.4.8` for the SQL task (also declared in the ADF activity).

Before a cloud run:

1. Add this repository to the workspace and pin a reviewed commit. Set `repo_root` to
   its filesystem path, such as `/Workspace/Repos/<user>/reLens`.
2. Put the synthetic input bundle in a readable Volume directory under `/Volumes/...`.
   Choose a separate writable Volume output directory. Both notebooks must access it.
3. Provision a SQL Server-compatible database reachable from the cluster on port 1433.
   The loader requires schema/table/view creation plus read/write access inside that database;
   the notebook does not create a server or database. Use a dedicated database principal.
4. Store the SQL username/password in a Databricks secret scope. Notebook parameters contain
   only scope/key names. Grant the execution identity permission to use those secrets.
5. Configure network routing/firewall and trusted TLS certificates. The client requires
   encrypted transport; certificate trust must also be validated for the deployed endpoint.
   Docker localhost exposure is not a cloud network configuration.
6. Run the training notebook, then pass its exact `output_directory` to the SQL notebook.
   Record workspace/runtime/commit/run IDs and result counts as cloud evidence.

## Azure Data Factory template

`azure/adf/template.json` defines a factory, a managed-identity Databricks linked service,
and a pipeline with two notebook activities:

`TransformTraining -> (Succeeded) -> LoadSqlServer`.

The SQL activity receives the exact artifact directory from the first notebook's
`runOutput`. It does not discover a mutable "latest" directory. Each activity has bounded
retry and timeout; pipeline concurrency is 1. No recurring trigger is installed.
ADF orchestrates the existing bundle; an ADF Copy activity from an external system is not
implemented or claimed.

Required template parameters cover the factory/workspace/cluster IDs, notebook and repo
paths, shared Volume directories, SQL hostname/database, and secret scope/key names.
No access token or SQL password belongs in the template or parameter files.
Copy `azure/adf/parameters.example.json` to the ignored `parameters.local.json` and
replace all example values with the target test environment. Notebook paths are workspace
paths; use the path reported by that workspace rather than assuming a filesystem path.

The template uses an existing interactive cluster. The factory's system-assigned identity
must be granted appropriate Azure/Databricks workspace and cluster permissions; the cluster
execution identity needs Volume and secret access. These grants are not created by this
template. A cloud operator must also manage cluster startup/costs.

When a subscription is available, first perform an authenticated ARM deployment validation
and review its output, deploy to a test resource group, configure permissions, and trigger
one manual run. Save ADF activity outputs and Databricks run IDs; retry the same input and
confirm both stages reuse the published build. The local `check_azure_assets.py` checks
JSON syntax, notebook Python syntax, parameter wiring and the success dependency only.
It cannot validate RBAC, networking, an ARM deployment or cloud execution.

## Limits and interview wording

This is a training-dataset projection, not a trained ML model or an evaluator. Keeping
splits separate does not resolve pre-existing cross-split duplicate candidates in the corpus.
No Spark speedup, distributed-scale throughput, production availability, multi-country
ingestion, external monitoring or exactly-once delivery is claimed.

Inputs, reference comparison and SQL batch inserts are bounded in driver memory. This is
appropriate for the existing 11k-review corpus; larger data would require distributed
validation, partitioned reconciliation and partitioned JDBC staging with a controlled
transactional publish step. The SQL loader uses a Python TDS client rather than claiming
distributed JDBC writes. Inserts are sent in batches of up to 1,000 statements while
remaining inside one snapshot transaction.

Defensible wording after local tests pass: "Implemented and locally verified a PySpark
training-data pipeline with Parquet, transactional SQL Server loading and full-row quality
checks; prepared Databricks notebooks and ADF orchestration for cloud validation."

Do not describe ADF/Databricks as deployed or operated until the cloud run exists.

## References

- [ADF Databricks Notebook activity](https://learn.microsoft.com/en-us/azure/data-factory/transform-data-databricks-notebook)
- [ADF Databricks linked service](https://learn.microsoft.com/en-us/azure/data-factory/compute-linked-services#azure-databricks-linked-service)
- [SQL Server Docker setup](https://learn.microsoft.com/en-us/sql/linux/quickstart-install-connect-docker?view=sql-server-ver17)
- [PySpark 3.5 installation](https://spark.apache.org/docs/3.5.8/api/python/getting_started/install.html)
