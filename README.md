# reLens

**From Vietnamese phone reviews to a tested data pipeline, an aspect-sentiment model and answers that cite their sources.**

A review such as "Pin tụt nhanh nhưng camera chụp đẹp" praises the camera and criticises the battery. reLens stores 11,122 such reviews with full lineage, learns to tell the two opinions apart, and answers questions like "pin có bền không?" with counts and quoted reviews.

Python · SQL · PostgreSQL · PySpark · SQL Server · scikit-learn · ONNX Runtime · FastAPI · MCP · Claude API · Docker · GitHub Actions

## Results

| Measured | Result |
|---|---|
| Stored data against the source files | 11,122 reviews and 36,368 annotations match row by row |
| Restored backup against the source database | Every table has the same row count and content hash |
| Aspect and sentiment both right (strict micro-F1, 2,224 Test reviews) | **0.762** for the served model, **0.846** for a fine-tuned PhoBERT, 0.288 for a majority baseline |
| The same reviews with accents removed | 0.751 for the served model, 0.818 for PhoBERT |
| Relevant reviews among the first 10 found (36 Test queries) | **77%**, against 60% for BM25 keyword search |
| Time per request on one laptop, median | 16 ms to classify, 26 ms to search, 69 ms to answer |

## Architecture

```mermaid
flowchart LR
    CSV["CSV + source manifest"] --> Bundle["Audit, validate, version"]
    Bundle --> PG[("PostgreSQL<br/>snapshot + marts")]
    Bundle --> Spark["PySpark / Parquet"] --> MSSQL[("SQL Server")]
    Events["Synthetic event batches"] --> PG
    Bundle --> Views["Features + targets"] --> UI["Annotation dashboard"]
    Views --> Train["Train, choose on Dev,<br/>score Test once"]
    Train --> Reg["Registry<br/>gate + rollback"]
    Reg --> Batch["Batch scoring"] --> PG
    Reg --> Drift["Drift check"]
    Reg --> Index["Search index<br/>BM25 + embeddings + tags"]
    Index --> API["FastAPI"]
    Index --> MCP["MCP server"]
    Claude["Claude, optional"] -.-> API
```

The [data layer in detail](docs/images/architecture.png) includes two Databricks notebooks and an ADF template. **They have not run in the cloud.**

## Run it

The review corpus cannot be redistributed, so a generator writes an invented one and runs the real code on it: pipeline, training, index and API. Python 3.11+, no Docker, no API key.

```powershell
git clone https://github.com/m1hdat/reLens.git
cd reLens
python -m pip install -r requirements-ai.txt
python -X utf8 -m relens.synthetic --output tmp/demo
python -X utf8 -m relens.ai.search --root tmp/demo build      # downloads a 118 MB embedding model once
$env:RELENS_ROOT = "tmp/demo"
python -m uvicorn --factory relens.api.app:create_app --port 8000
```

Open <http://127.0.0.1:8000/docs> and try `POST /v1/analyze`. Scores on invented text are meaningless; the results above come from the real corpus.

Other parts: [PostgreSQL pipeline and dashboard](docs/WAREHOUSE.md) · [Spark and SQL Server](docs/AZURE.md) · [optional Claude setup](docs/AI.md#claude)

## Decisions worth a look

- **Build IDs are hashes** of inputs, configuration and code. A rerun returns `REUSED`; a changed input gets a new ID instead of overwriting data.
- **A simple model, measured properly.** Adding an accent-free channel and accent-stripped training copies raised F1 on text without diacritics from 0.42 to 0.75. Sentence embeddings added 0.002 to detection F1, so the classifier does not use them.
- **The served model is not the most accurate one.** PhoBERT, fine-tuned on a Kaggle GPU with three seeds, beats it by 0.084 strict F1 (95% interval 0.075–0.092). It is also about 50 times larger and 6 times slower on a laptop CPU, and its license needs clearing first. [The comparison](docs/ML.md#comparison-with-phobert) includes a first round that failed and why.
- **The language model is not trusted.** A claim is shown only if its quote occurs word for word in the cited review and its numbers are in the evidence. Counts come from data, never from the model's reading of a sample.
- **SQL checks Python.** Prediction quality is recomputed by a SQL view, and scoring fails when the two disagree.

![Annotation dashboard with aspect counts and sentiment distribution](docs/images/dashboard-overview.png)

*Local dashboard on the Train split. It shows dataset annotations, not predictions.*

## Verification

| Suite | Tests | Scope |
|---|---:|---|
| Core | 69 | Audit, validation, ingestion, serving, dashboard, recovery, Azure contracts |
| PostgreSQL | 31 | Loads, concurrency, migrations, backup and restore, predictions; real database |
| ML | 29 | Metrics, training, reproducibility, registry, gate, drift, PhoBERT comparison |
| AI | 35 | Search, citation checks, HTTP API, MCP over stdio, Claude SDK against a local stub |
| Spark + SQL Server | 8 | Parquet parity, rollback, reuse, corruption, concurrent writers |

CI runs these on synthetic data. [How to reproduce, and what was last run where](docs/VERIFICATION.md) · [CI runs](https://github.com/m1hdat/reLens/actions)

## Limits

- The corpus is a static benchmark and the incremental events are synthetic. Nothing here runs in production or has been load tested.
- The source audit stays at **WARN**: provenance is incomplete and some reviews nearly repeat across splits. Removing those from Test changes strict F1 by less than 0.001.
- The search questions were written for this project, and questions without accents are refused too often.
- No paid Claude call has been made, so there is no quality result for Claude.

## Documentation

[Model](docs/ML.md) · [Search and answers](docs/AI.md) · [Warehouse](docs/WAREHOUSE.md) · [Azure extension](docs/AZURE.md) · [Data contract](docs/DATA_CONTRACT.md) · [Verification](docs/VERIFICATION.md)
