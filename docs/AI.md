# Search and grounded answers

Ask a question in Vietnamese and get statistics plus quoted reviews, or a refusal when the
reviews do not cover it. The default path runs offline on CPU. Claude is optional.

```powershell
python -m pip install -r requirements-ai.txt                              # Python 3.11+
python -X utf8 -m relens.ai.search build                                  # needs a trained model; a few minutes on CPU
python -X utf8 -m relens.ai.search query "pin tụt nhanh"
python -m uvicorn --factory relens.api.app:create_app --port 8000 --no-access-log
```

The first run downloads the embedding model (about 118 MB). For the synthetic project, add
`--root tmp/demo` before `build` or `query` and set `RELENS_ROOT` to `tmp/demo` for the API.

## How an answer is made

```mermaid
flowchart LR
    Q[Question] --> S[BM25 + embeddings<br/>rank fusion]
    Q --> T[Aspect model<br/>tags the question]
    T --> S
    S --> G{About phones?}
    G -- no --> X[out_of_scope]
    G -- yes --> E[Quotes from both sides<br/>+ statistics over all reviews]
    E --> D[Draft: Claude or template]
    D --> V{Checks in code}
    V -- some claims pass --> A[answered]
    V -- none pass --> I[insufficient_evidence]
```

- **Search** fuses BM25 with `multilingual-e5-small`, an int8 model on ONNX Runtime with a
  pinned revision. Embeddings find paraphrases but confuse polarity: "pin tụt nhanh" is close
  to "sạc nhanh pin trâu". The aspect model therefore tags reviews and questions, and search
  keeps only matching tags.
- **Statistics** come from every tagged review. The language model never counts, because it
  sees eight reviews, not eleven thousand.
- **Checks** apply to every generator. A claim survives only if its quote occurs word for word
  in the review it cites and each number it states is in that review or in the statistics.
- **Refusal** happens before the language model is called, so off-topic questions cost nothing.

The steps are fixed in code. The task is always "retrieve, draft, check", so an agent that
chooses its own steps would add cost and make tests harder without adding a capability. For
open-ended use there is an MCP server.

## Evaluation

`python -X utf8 -m relens.ai.evaluate` needs no judge model. A retrieved review is relevant
if its **human annotation** has the aspect and polarity of the query. The Test index holds
only Test reviews, which the tagging model never saw.

Precision@10 on 36 Test queries:

| Search | With accents | Accents removed |
|---|---:|---:|
| BM25 | 0.600 | 0.475 |
| Embeddings | 0.639 | 0.211 |
| Hybrid | 0.686 | 0.367 |
| Hybrid + tags | 0.772 | 0.686 |

Tags add 0.04 to 0.13 with accents and 0.24 to 0.40 without (95% bootstrap interval over queries).

| Scope check, 15 phone and 15 off-topic Test questions | With accents | Accents removed |
|---|---:|---:|
| Phone questions kept | 15 of 15 | 9 of 15 |
| Off-topic questions refused | 14 of 15 | 14 of 15 |

For the 15 phone questions, the offline generator answered all 15 with 119 quotes.
Annotators marked the same aspect for 92% of them and also the same polarity for
80%.

Read these numbers with care:

- The queries were written for this project. They are not logged user questions, and 36 is few.
- The retrieval Test numbers were looked at more than once during development. Settings were
  chosen on Dev, but this is weaker than a single-use test set. The scope questions are a
  second set, written after the first one had been seen, and the threshold was then fixed.
- Questions without accents are refused too often.

## Claude

```powershell
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
$env:RELENS_ENABLE_CLAUDE = "1"        # the API then accepts "generator": "claude"
python -X utf8 -m relens.ai.evaluate --claude      # paid: 15 questions
```

- The default model is `claude-opus-5-6`, which needs 30-day data retention. Set
  `RELENS_LLM_MODEL` to use another one.
- **Review excerpts leave the machine.** Phone numbers and email addresses are removed first
  and internal review IDs are never sent. Check your right to share the corpus before enabling it.
- Output follows a JSON schema. A request declined by a safety classifier is retried on a
  model chosen by the API (`fallbacks`). On any failure the offline generator answers and
  `fallback_reason` says why.
- **Not verified:** no paid call has been made. Tests run the real SDK against a local stub,
  which proves the request format and error handling, not answer quality.

## HTTP API

| Route | Purpose |
|---|---|
| `POST /v1/analyze` | Aspects, sentiment and evidence for 1–64 reviews |
| `GET /v1/search` | Reviews for a query, with optional `aspect` and `sentiment` |
| `GET /v1/statistics` | Counts per aspect over the index |
| `POST /v1/ask` | Grounded answer |
| `GET /v1/model` | Model ID, index ID and Test metrics |
| `GET /healthz`, `/readyz`, `/metrics` | Health, readiness and Prometheus metrics |

Set `RELENS_API_KEY` to require the `X-API-Key` header on `/v1`. Without an index,
classification keeps working and search returns 503. `infra/api.Dockerfile` builds an image
without PyTorch; the private model and index are mounted at runtime, not copied into it.
There is no rate limit, so put a gateway in front before exposing it.

Measured on one laptop with 11,122 reviews and one request at a time: classifying a review
took 16 ms (median), search 26 ms and an offline answer 69 ms. This is not a load test.

## MCP server

`relens/ai/mcp_server.py` offers `search_reviews`, `aspect_statistics` and `analyze_review`
over stdio. All three only read. Example client configuration:

```json
{"mcpServers": {"relens": {"command": "python", "args": ["-X", "utf8", "-m", "relens.ai.mcp_server"], "env": {"PYTHONPATH": "C:/path/to/reLens"}}}}
```

An assistant connected to this server sends the returned reviews to its own provider.

## Limits

- The checks prove where a quote comes from. They do not prove that the quote supports the
  statement, and a review can itself be wrong or contain instructions. The prompt marks
  reviews as data; code cannot remove that risk completely.
- Statistics are model predictions, with the error rates in [ML.md](ML.md).
- The corpus has no phone model or date, so "is phone X good?" cannot be answered per product.
- The embedding file is quantized for CPUs with AVX-512 VNNI. Other CPUs can run it, but
  scores may differ slightly.
