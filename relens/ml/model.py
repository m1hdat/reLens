"""Aspect detection plus aspect-level sentiment with sparse linear models.

Two details matter more than the choice of classifier (see docs/ML.md for the ablation):

* A second TF-IDF channel without diacritics, and accent-stripped copies of the training
  reviews, keep the model usable on 'pin tut nhanh' as well as 'pin tụt nhanh'.
* Sentiment for an aspect sees the whole review and the clause that mentions that aspect,
  so 'pin tốt nhưng camera mờ' can be positive for one aspect and negative for the other.

A fitted model is a few arrays and two vocabularies. It is stored as .npz and .json, not
pickle, so loading an artifact can never execute code.
"""
import json
from dataclasses import asdict, dataclass

import numpy as np
import scipy.sparse as sp
from joblib import Parallel, delayed
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

from relens.data import ASPECTS, DETECTION_ASPECTS, SENTIMENTS, Split
from relens.text import normalize, split_clauses, strip_accents

N = len(ASPECTS)
ABSENT = -1


def plain(text):
    return strip_accents(normalize(text))


PREPROCESSORS = {"word": normalize, "plain": plain}


@dataclass(frozen=True)
class Config:
    name: str
    channels: tuple = ("word", "plain")
    accent_augmentation: bool = True
    focus_clause: bool = True
    detection_c: float = 4.0
    sentiment_c: float = 4.0
    min_df: int = 2


def vectorizer(channel, **options):
    return TfidfVectorizer(preprocessor=PREPROCESSORS[channel], token_pattern=r"(?u)\b\w+\b",
                           ngram_range=(1, 2), sublinear_tf=True, dtype=np.float32, **options)


def fit_binary(x, y, c):
    """Weights and bias; a class never or always seen in training becomes a constant."""
    if y.min() == y.max():
        return np.zeros(x.shape[1], np.float32), np.float32(8.0 if y[0] else -8.0)
    fitted = LogisticRegression(C=c, solver="liblinear", random_state=0).fit(x, y)
    return fitted.coef_[0].astype(np.float32), np.float32(fitted.intercept_[0])


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def with_plain_copies(split):
    """Training reviews followed by the same reviews typed without diacritics."""
    return Split(split.ids * 2, split.texts + [strip_accents(t) for t in split.texts],
                 np.vstack([split.presence] * 2), np.vstack([split.sentiment] * 2))


class AbsaModel:
    def __init__(self, config, vectorizers, detection, sentiment, thresholds):
        self.config = config
        self.vectorizers = vectorizers
        self.detection_w, self.detection_b = detection      # (11, V), (11,)
        self.sentiment_w, self.sentiment_b = sentiment      # (10, 3, V or 2V), (10, 3)
        self.thresholds = np.asarray(thresholds, dtype=np.float32)

    # ---- features -------------------------------------------------------------------
    def features(self, texts):
        return sp.hstack([self.vectorizers[c].transform(texts) for c in self.config.channels], format="csr")

    def focus_clauses(self, texts):
        """For every review, the clause with the highest detection score per aspect."""
        clauses, starts = [], [0]
        for text in texts:
            clauses += split_clauses(text)
            starts.append(len(clauses))
        x = self.features(clauses)
        scores = x @ self.detection_w[:N].T + self.detection_b[:N]
        best = np.stack([starts[i] + scores[starts[i]:starts[i + 1]].argmax(axis=0) for i in range(len(texts))])
        return clauses, x, best

    # ---- training -------------------------------------------------------------------
    @classmethod
    def fit(cls, train, config, jobs=4):
        vectorizers = {c: vectorizer(c, min_df=config.min_df).fit(train.texts) for c in config.channels}
        data = with_plain_copies(train) if config.accent_augmentation else train
        model = cls(config, vectorizers, (None, None), (None, None), np.full(len(DETECTION_ASPECTS), 0.5))
        x = model.features(data.texts)
        run = Parallel(n_jobs=jobs, backend="threading")
        heads = run(delayed(fit_binary)(x, data.presence[:, k], config.detection_c)
                    for k in range(len(DETECTION_ASPECTS)))
        model.detection_w, model.detection_b = np.stack([w for w, _ in heads]), np.array([b for _, b in heads])
        clause_x, best = (model.focus_clauses(data.texts)[1:] if config.focus_clause else (None, None))
        tasks = []
        for a in range(N):
            rows = np.flatnonzero(data.sentiment[:, a] >= 0)
            seen = x[rows] if not config.focus_clause else sp.hstack([x[rows], clause_x[best[rows, a]]], format="csr")
            for c in range(len(SENTIMENTS)):
                target = (data.sentiment[rows, a] == c).astype(np.int8)
                tasks.append(delayed(fit_binary)(seen, target if len(rows) else np.zeros(1, np.int8), config.sentiment_c))
        heads = run(tasks)
        width = x.shape[1] * (2 if config.focus_clause else 1)
        model.sentiment_w = np.stack([w for w, _ in heads]).reshape(N, len(SENTIMENTS), width)
        model.sentiment_b = np.array([b for _, b in heads]).reshape(N, len(SENTIMENTS))
        return model

    def tune_thresholds(self, split):
        """Per-aspect cut-off with the best F1 on ``split``; call this with Dev only."""
        probability = self.probabilities(split.texts)
        grid = np.arange(0.10, 0.90, 0.02)
        chosen = []
        for k in range(len(DETECTION_ASPECTS)):
            gold = split.presence[:, k].astype(bool)
            hit = probability[:, k][:, None] >= grid[None, :]
            tp = (hit & gold[:, None]).sum(0)
            score = 2 * tp / np.maximum(hit.sum(0) + gold.sum(), 1)
            # Ties go to the cut-off closest to 0.5, which is the least fitted choice.
            chosen.append(min(np.flatnonzero(score == score.max()), key=lambda i: abs(grid[i] - 0.5)))
        self.thresholds = grid[chosen].astype(np.float32)
        return self

    # ---- inference ------------------------------------------------------------------
    def probabilities(self, texts):
        return sigmoid(self.features(texts) @ self.detection_w.T + self.detection_b)

    def sentiment_scores(self, texts, x=None):
        x = self.features(texts) if x is None else x
        if not self.config.focus_clause:
            clauses, best = None, None
            raw = np.stack([x @ self.sentiment_w[a].T + self.sentiment_b[a] for a in range(N)], axis=1)
        else:
            clauses, clause_x, best = self.focus_clauses(texts)
            width = x.shape[1]
            raw = np.stack([x @ self.sentiment_w[a][:, :width].T + clause_x[best[:, a]] @ self.sentiment_w[a][:, width:].T
                            + self.sentiment_b[a] for a in range(N)], axis=1)
        scores = sigmoid(raw)
        return scores / scores.sum(axis=2, keepdims=True), clauses, best

    def predict(self, texts):
        """Arrays for evaluation and batch scoring."""
        x = self.features(texts)
        probability = sigmoid(x @ self.detection_w.T + self.detection_b)
        presence = probability >= self.thresholds
        scores, clauses, best = self.sentiment_scores(texts, x)
        polarity = scores.argmax(axis=2)
        return {"probability": probability, "presence": presence, "any_sentiment": polarity,
                "sentiment": np.where(presence[:, :N], polarity, ABSENT), "sentiment_scores": scores,
                "clauses": clauses, "best_clause": best}

    def explain(self, texts):
        """JSON-ready predictions with the clause that supports each aspect."""
        out = self.predict(texts)
        result = []
        for i, text in enumerate(texts):
            found = []
            for k in np.flatnonzero(out["presence"][i]):
                item = {"aspect": DETECTION_ASPECTS[k], "probability": round(float(out["probability"][i, k]), 4),
                        "sentiment": None, "sentiment_scores": None, "evidence": None}
                if k < N:
                    item["sentiment"] = SENTIMENTS[out["sentiment"][i, k]]
                    scores = out["sentiment_scores"][i, k].tolist()
                    item["sentiment_scores"] = {s: round(v, 4) for s, v in zip(SENTIMENTS, scores, strict=True)}
                    item["evidence"] = out["clauses"][out["best_clause"][i, k]] if out["clauses"] else text
                found.append(item)
            result.append(sorted(found, key=lambda r: -r["probability"]))
        return result

    # ---- storage --------------------------------------------------------------------
    def to_files(self):
        """File name -> bytes. Same data and code give the same bytes."""
        import io
        buffer = io.BytesIO()
        np.savez_compressed(buffer, detection_w=self.detection_w, detection_b=self.detection_b,
                            sentiment_w=self.sentiment_w, sentiment_b=self.sentiment_b, thresholds=self.thresholds,
                            **{f"idf_{c}": self.vectorizers[c].idf_.astype(np.float32) for c in self.config.channels})
        terms = {c: [t for t, _ in sorted(v.vocabulary_.items(), key=lambda kv: kv[1])] for c, v in self.vectorizers.items()}
        meta = {"config": asdict(self.config), "aspects": DETECTION_ASPECTS, "sentiments": SENTIMENTS, "terms": terms}
        return {"weights.npz": buffer.getvalue(),
                "model.json": json.dumps(meta, ensure_ascii=False, sort_keys=True).encode("utf-8")}

    @classmethod
    def from_files(cls, files):
        import io
        meta = json.loads(files["model.json"])
        if meta["aspects"] != DETECTION_ASPECTS or meta["sentiments"] != SENTIMENTS:
            raise ValueError("The model was trained with a different label order.")
        arrays = np.load(io.BytesIO(files["weights.npz"]), allow_pickle=False)
        config = Config(**{**meta["config"], "channels": tuple(meta["config"]["channels"])})
        vectorizers = {}
        for channel, terms in meta["terms"].items():
            vectorizers[channel] = vectorizer(channel, vocabulary={t: i for i, t in enumerate(terms)})
            vectorizers[channel].idf_ = arrays[f"idf_{channel}"]
        return cls(config, vectorizers, (arrays["detection_w"], arrays["detection_b"]),
                   (arrays["sentiment_w"], arrays["sentiment_b"]), arrays["thresholds"])
