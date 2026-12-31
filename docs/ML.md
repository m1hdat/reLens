# Aspect and sentiment model

The model reads one Vietnamese phone review and returns the aspects it mentions, the
sentiment of each aspect and the clause that supports it. It trains on a laptop CPU in under
a minute, and the stored model is about 10 MB.

```powershell
python -m pip install -r requirements-ml.txt      # Python 3.11+
python -X utf8 -m relens.synthetic                # invented corpus in tmp/demo, pipeline and training
```

With the authorized corpus under `data/` and a finished `run_pipeline.py`:

```powershell
python -X utf8 -m relens.ml.train                 # train, choose on Dev, score Test once, gate
python -X utf8 -m relens.ml.registry show         # champion and history; "rollback" goes back one
python -X utf8 -m relens.ml.batch --split Test    # store predictions in PostgreSQL, compare SQL with Python
python -X utf8 -m relens.ml.monitor --split Test  # drift; exit 0 stable, 2 warning, 3 alert
```

## Results on Test

Test has 2,224 reviews. "Strict" counts a prediction as correct only if both the aspect and
its sentiment match. "Detection" ignores sentiment. Both cover the 10 named aspects; `OTHERS`
has no sentiment label and is reported on its own.

| Metric | Majority baseline | Model | 95% interval |
|---|---:|---:|---|
| Detection micro-F1 | 0.457 | **0.867** | 0.860–0.873 |
| Detection macro-F1 | 0.146 | **0.824** | |
| Strict micro-F1 | 0.288 | **0.762** | 0.752–0.772 |
| Strict macro-F1 | 0.091 | **0.719** | |
| Sentiment accuracy on annotated aspects | 0.613 | **0.868** | |

Intervals come from a bootstrap over reviews. The baseline predicts every aspect that
occurs in at least half of Train, with its most common sentiment.

Removing the 12 Test reviews that nearly duplicate a Train or Dev review gives a strict
micro-F1 of 0.7615, so those duplicates do not explain the result. The UIT-ViSFD paper
reports 84.48% and 63.06%, but its averaging and aspect set differ, so the numbers should
not be compared directly.

### Where it is weak

| Aspect | Support | Detection F1 | Strict F1 |
|---|---:|---:|---:|
| BATTERY | 1,014 | 0.960 | 0.831 |
| CAMERA | 588 | 0.922 | 0.792 |
| GENERAL | 1,381 | 0.842 | 0.781 |
| PERFORMANCE | 1,172 | 0.875 | 0.756 |
| SER&ACC | 593 | 0.827 | 0.746 |
| FEATURES | 711 | 0.856 | 0.744 |
| PRICE | 569 | 0.873 | 0.720 |
| DESIGN | 398 | 0.772 | 0.690 |
| SCREEN | 269 | 0.742 | 0.655 |
| STORAGE | 27 | 0.571 | 0.476 |
| OTHERS | 513 | 0.498 | none |

`STORAGE` has only 27 Test examples, so its score is unstable. `OTHERS` is a catch-all label
without its own vocabulary. Neutral is the hardest sentiment: F1 0.581, against 0.913 for
Positive and 0.873 for Negative.

## What each idea contributes

Every row adds one idea to the previous row. Scores are strict micro-F1 on Dev.

| Configuration | With accents | Accents removed |
|---|---:|---:|
| TF-IDF of words and word pairs | 0.7489 | 0.4246 |
| + second TF-IDF channel without accents | 0.7537 | 0.6868 |
| + accent-stripped copies of the training reviews | 0.7517 | 0.7453 |
| + the clause that mentions the aspect, for sentiment | **0.7664** | **0.7518** |

- The configuration is chosen by the mean of the two columns.
- "Accents removed" is a stress test. Only about 0.06% of this corpus is written without
  accents, so the gain there matters for queries and other sources, not for the Test score.
- Combining the first row with sentence embeddings raised its Dev detection micro-F1 from
  0.8711 to 0.8735. That did not justify an embedding call for every classified review, so
  the classifier does not use them.
- A fine-tuned PhoBERT is more accurate than all of these, at a higher cost; see below.

## Comparison with PhoBERT

Training PhoBERT needs a GPU, so it runs in a [Kaggle notebook](../notebooks/phobert_kaggle.ipynb)
and is scored here. **PhoBERT is clearly better.** The linear model is still the one that is
served, for the reasons below.

| Test, PhoBERT as the mean of 3 seeds | Served model | PhoBERT v2 |
|---|---:|---:|
| Strict micro-F1 | 0.762 | **0.846** |
| Strict macro-F1 | 0.719 | **0.827** |
| Detection micro-F1 | 0.867 | **0.921** |
| Sentiment accuracy | 0.868 | **0.911** |
| Strict micro-F1, accents removed | 0.751 | **0.818** |

The strict difference is 0.084, with a paired 95% interval of 0.075 to 0.092. The three seeds
scored 0.846, 0.846 and 0.845, and 0.845 on average without the 12 near-duplicate reviews.
Seed 1 is ahead on all ten aspects, most of all on the weak ones: SCREEN 0.83 against 0.66,
DESIGN 0.84 against 0.69, and STORAGE 0.76 against 0.48 with only 27 examples.

Accents matter here too. Strict micro-F1 on Dev after 15 epochs:

| Training reviews | Encoder learning rate | With accents | Accents removed |
|---|---:|---:|---:|
| As written | 2e-5 | 0.842 | 0.637 |
| As written | 4e-5 | 0.847 | 0.652 |
| 30% without accents | 2e-5 | 0.846 | 0.812 |
| 30% without accents | 4e-5 | **0.847** | **0.817** |

### Why it is not served yet

- **Weights.** The notebook returns probabilities, not a model. Serving needs a run that keeps
  the weights and passes the registry and its gate.
- **Cost.** An encoder of this size has 134 million parameters, 538 MB in 32-bit floats, against
  about 10 MB. On one laptop CPU it took about 80 ms per review (median), against 13 ms for the served
  model. This was measured with random weights in PyTorch; an int8 ONNX export was not tried.
- **Evidence.** The served model also returns the clause behind each decision, and answers quote
  it. PhoBERT would need its own way to produce that.
- **License.** The PhoBERT v2 weights are AGPL-3.0, which has to be cleared before they are served.

If accuracy mattered more than these costs, PhoBERT would be the right choice.

### What went wrong first

Round 1 scored only 0.673. Its Dev loss was still falling at the last of 6 epochs, so it was
undertrained, not weak. The cause was the output layer written for this project, which learned
too slowly. Round 2 normalizes the word vectors, adds their mean, raises the learning rate of
that layer from 2e-4 to 5e-3 and trains for 15 epochs. Dev loss after 6 epochs went from 0.30
to about 0.13. The changes were chosen from Dev curves and small stand-in models, but after
the round 1 Test score had been seen.

### Run it

```powershell
python -m pip install -r requirements-phobert.txt
python -X utf8 -m relens.ml.phobert export              # tmp/phobert_bundle.zip, for a private Kaggle dataset
python -X utf8 -m relens.ml.phobert score FILE.npz      # after the notebook has finished
```

- The bundle has Train and Dev labels but no Test labels and no review IDs. The notebook
  returns probabilities for epochs 9, 12 and 15, and the choice of variant and epoch is made here on
  Dev, with the same rule, thresholds and evaluator as the current model.
- Four variants run with three seeds each. The notebook took 53 minutes on two T4 GPUs.
- The report gives every seed and a paired bootstrap interval for the difference from the
  champion. If zero lies inside the interval, there is no clear winner.
- The bundle contains review text. Phone numbers and email addresses are removed, but the
  corpus may not be redistributed, so the Kaggle dataset must stay private.
- PhoBERT v2 needs a Hugging Face login and is licensed under AGPL-3.0. Its weights are used
  for measurement only and are not part of this repository.

## How the score is protected

1. Train fits the weights. Dev chooses thresholds and configuration. Test is scored after
   that choice, and the promotion gate reads Dev metrics only.
2. A test refits the model from Train and Dev alone and checks that the files are identical
   byte for byte to the stored model.
3. SQL view `mart.model_aspect_quality` recomputes the counts from stored predictions. Batch
   scoring fails if they differ from the Python evaluator.

## Registry, gate and rollback

The model ID is the SHA-256 of its recipe: serving build ID, configuration, library versions
and hashes of the code that shapes predictions. The same recipe must produce the same
bytes; otherwise publishing fails.

A candidate replaces the champion only if it beats the majority baseline, loses at most
0.002 strict micro-F1 (0.005 without accents), and loses at most 0.03 on any aspect with 50
or more Dev examples. Promotions and rollbacks are appended to `models/history.jsonl`.
The search index stores the model ID, so rebuild it after the champion changes.
Artifacts are `.npz` and `.json`, so loading one cannot run code as a pickle can. Hashes are
checked at load time.

`models/` is ignored by Git because the vocabulary comes from the private corpus.

## Drift

Each model stores a profile of Dev: review length, share of unknown words, aspects per
review, aspect rates and share of text without accents. The monitor compares a batch of at
least 200 texts with it. The first three use the population stability index with the usual
0.10 and 0.25 limits; the last two use absolute differences with the same limits.

On the real corpus, Test is `STABLE`. The same reviews without accents raise `ALERT`. Drift
says that the input changed. It cannot say that quality fell; that needs new labels.

## Limits

- The corpus is one static set of phone reviews. Other products are untested.
- No one relabelled the errors, so annotation noise is not separated from model error.
- Retraining is started by hand, and drift alerts are exit codes that a scheduler would have
  to act on.
