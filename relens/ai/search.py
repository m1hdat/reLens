"""Hybrid review search: BM25 + dense vectors, fused by rank, filtered by model tags.

python -X utf8 -m relens.ai.search build [--splits Train Dev Test]
python -X utf8 -m relens.ai.search query "pin có bền không"

Embeddings find paraphrases but often confuse polarity: 'pin tụt nhanh' lands close to
'sạc nhanh pin trâu'. The aspect model therefore tags both the reviews and the question.
Tags are predictions, not annotations, because new reviews arrive without labels.
"""
import argparse
import json
import re
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from sklearn.feature_extraction.text import CountVectorizer

from relens import ROOT
from audit_dataset import sha256, write_json
from ingest_dataset import json_bytes, jsonl_bytes, staging_directory
from build_serving import read_jsonl
from relens.data import ASPECTS, SENTIMENTS, SPLITS, load_dataset
from relens.ml.model import plain
from relens.text import normalize, strip_accents

WORD = re.compile(r"(?u)\b\w+\b")
QUESTION = re.compile(r"\?|\b(?:không|khong|ko|hông|chưa|chua|thế nào|the nao|ra sao|như nào|nhu nao|"
                      r"bao nhiêu|bao nhieu|gì|gi)\s*$")
CANDIDATES, RRF_K = 100, 60
CONFIDENT = 0.80
# Chosen with Dev questions only (docs/AI.md). The mean of the closest 1% of reviews moves
# far less with index size than the single best score, so one threshold fits every index.
TAG_CONFIDENCE = 0.5
SCOPE_SHARE, MIN_SIMILARITY = 0.01, 0.85
MIN_ASPECT_PROBABILITY = 0.90


def tokens(text):
    """Exact words plus an accent-free copy, so both spellings of a query can match."""
    return WORD.findall(normalize(text)) + ["~" + w for w in WORD.findall(plain(text))]


class Bm25:
    def __init__(self, texts, k1=1.5, b=0.75):
        self.vectorizer = CountVectorizer(analyzer=tokens, dtype=np.float32)
        counts = self.vectorizer.fit_transform(texts).tocoo()
        length = np.bincount(counts.row, counts.data, minlength=len(texts))
        frequency = np.bincount(counts.col, minlength=counts.shape[1])
        idf = np.log(1 + (len(texts) - frequency + 0.5) / (frequency + 0.5))
        norm = k1 * (1 - b + b * length[counts.row] / max(length.mean(), 1e-9))
        weight = idf[counts.col] * counts.data * (k1 + 1) / (counts.data + norm)
        self.weights = sp.csc_matrix((weight, (counts.row, counts.col)), shape=counts.shape)

    def scores(self, query):
        seen = np.unique(self.vectorizer.transform([query]).indices)
        return np.asarray(self.weights[:, seen].sum(axis=1)).ravel()


def top(scores, limit, allowed=None):
    """Best positions first; ties keep corpus order so results are reproducible."""
    if allowed is not None:
        scores = np.where(allowed, scores, -np.inf)
    order = np.argsort(-scores, kind="stable")[:limit]
    return order[np.isfinite(scores[order])]


def scope_similarity(similarity):
    closest = max(1, int(len(similarity) * SCOPE_SHARE))
    return float(np.partition(similarity, -closest)[-closest:].mean())


def reciprocal_rank_fusion(rankings, size):
    fused = np.zeros(size)
    for ranking in rankings:
        fused[ranking] += 1.0 / (RRF_K + 1 + np.arange(len(ranking)))
    return fused


class ReviewIndex:
    def __init__(self, ids, texts, vectors, model, embedder, index_id="in-memory"):
        self.tag_confidence = TAG_CONFIDENCE
        self.ids, self.texts, self.vectors = ids, texts, vectors
        self.model, self.embedder, self.index_id = model, embedder, index_id
        self.bm25 = Bm25(texts)
        out = model.predict(texts)
        self.presence, self.sentiment = out["presence"][:, :len(ASPECTS)], out["sentiment"]
        # How sure the tag is: the aspect is there and has this polarity.
        self.confidence = out["probability"][:, :len(ASPECTS)] * out["sentiment_scores"].max(axis=2)

    def __len__(self):
        return len(self.ids)

    def intent(self, query):
        """Aspects named in the query, and its polarity when it states one."""
        out = self.model.predict([query])
        named = [ASPECTS[k] for k in np.flatnonzero(out["presence"][0, :len(ASPECTS)]) if ASPECTS[k] != "GENERAL"]
        polarity = None
        if not QUESTION.search(normalize(query)):
            rows = [ASPECTS.index(a) for a in named] or [ASPECTS.index("GENERAL")]
            scores = out["sentiment_scores"][0, rows].mean(axis=0)
            if scores.max() >= CONFIDENT:
                polarity = SENTIMENTS[int(scores.argmax())]
        return {"aspects": named, "sentiment": polarity}

    def in_scope(self, query, similarity):
        """Is this about phones? Embeddings answer that only for text with diacritics."""
        if strip_accents(query) != query:
            return scope_similarity(similarity) >= MIN_SIMILARITY
        probability = self.model.probabilities([query])[0, :len(ASPECTS)]
        return bool(probability.max() >= MIN_ASPECT_PROBABILITY)

    def tagged(self, aspects, sentiment=None):
        """Reviews tagged with any of the aspects, in the given polarity if there is one."""
        if not aspects:
            return np.ones(len(self), bool)
        columns = [ASPECTS.index(a) for a in aspects]
        if sentiment is None:
            return self.presence[:, columns].any(axis=1)
        match = self.sentiment[:, columns] == SENTIMENTS.index(sentiment)
        return (match & (self.confidence[:, columns] >= self.tag_confidence)).any(axis=1)

    def search(self, query, k=10, mode="hybrid", aspects=None, sentiment=None, use_intent=True):
        """Return hits plus the filter used. Explicit filters win over the detected intent."""
        if aspects is None and sentiment is None and use_intent:
            found = self.intent(query)
            aspects, sentiment = found["aspects"], found["sentiment"]
        aspects = aspects or []
        if sentiment is not None and not aspects:
            aspects = ["GENERAL"]
        allowed = self.tagged(aspects, sentiment)
        lexical = self.bm25.scores(query) if mode != "dense" else None
        dense = self.vectors @ self.embedder.queries([normalize(query)])[0] if mode != "bm25" else None
        if mode == "bm25":
            ranking = top(np.where(lexical > 0, lexical, -np.inf), k, allowed)
        elif mode == "dense":
            ranking = top(dense, k, allowed)
        else:
            lists = [top(np.where(lexical > 0, lexical, -np.inf), CANDIDATES, allowed), top(dense, CANDIDATES, allowed)]
            fused = reciprocal_rank_fusion(lists, len(self))
            ranking = top(np.where(fused > 0, fused, -np.inf), k)
        hits = [{"position": int(i), "review_id": self.ids[i], "text": self.texts[i],
                 "similarity": round(float(dense[i]), 4) if dense is not None else None} for i in ranking]
        return {"query": query, "filter": {"aspects": aspects, "sentiment": sentiment},
                "in_scope": None if dense is None else self.in_scope(query, dense), "hits": hits}

    def statistics(self, aspects=None):
        """Predicted polarity counts over the whole index, not over the retrieved hits."""
        rows = []
        for aspect in aspects or ASPECTS:
            column = ASPECTS.index(aspect)
            mentioned = int(self.presence[:, column].sum())
            counts = {s: int((self.sentiment[:, column] == i).sum()) for i, s in enumerate(SENTIMENTS)}
            rows.append({"aspect": aspect, "reviews_mentioning": mentioned, "reviews_total": len(self), "counts": counts,
                         "percent": {s: round(100 * n / mentioned, 1) if mentioned else None for s, n in counts.items()}})
        return {"source": "model predictions", "index_id": self.index_id, "aspects": rows}


def index_recipe(dataset, model_id, embedder_name, splits):
    return {"schema_version": 1, "serving_id": dataset.serving_id, "model_id": model_id,
            "embedder": embedder_name, "splits": list(splits)}


def build_index(root, dataset, model, model_id, embedder, splits=SPLITS, serve=True):
    """Embed the chosen splits once as an immutable build; ``serve`` makes it the live index."""
    ids = [i for s in splits for i in dataset.splits[s].ids]
    texts = [t for s in splits for t in dataset.splits[s].texts]
    recipe = index_recipe(dataset, model_id, embedder.name, splits)
    index_id = sha256(json_bytes(recipe))
    base = Path(root) / "data/index/v1"
    action = "REUSED"
    if not (base / index_id).exists():
        action = "CREATED"
        vectors = embedder.passages([normalize(t) for t in texts]).astype(np.float32)
        files = {"vectors.f32": vectors.tobytes(),
                 "reviews.jsonl": jsonl_bytes({"review_id": i, "text": t} for i, t in zip(ids, texts, strict=True))}
        base.mkdir(parents=True, exist_ok=True)
        with staging_directory(base) as stage:
            bundle = stage / "bundle"
            bundle.mkdir()
            for name, raw in files.items():
                (bundle / name).write_bytes(raw)
            write_json(bundle / "manifest.json", {"index_id": index_id, "recipe": recipe, "reviews": len(ids),
                                                  "dimension": vectors.shape[1],
                                                  "sha256": {n: sha256(raw) for n, raw in files.items()}})
            bundle.rename(base / index_id)
    if serve:
        write_json(Path(root) / "reports/index_latest.json", {"index_id": index_id, "action": action, "reviews": len(ids)})
    return index_id, action


def load_index(root, model, model_id, embedder, index_id=None):
    if index_id is None:
        index_id = json.loads((Path(root) / "reports/index_latest.json").read_text(encoding="utf-8"))["index_id"]
    if not re.fullmatch(r"[0-9a-f]{64}", index_id):
        raise ValueError("An index ID has 64 lowercase hex characters.")
    folder = Path(root) / "data/index/v1" / index_id
    manifest = json.loads((folder / "manifest.json").read_bytes())
    if sha256(json_bytes(manifest["recipe"])) != index_id:
        raise ValueError("Index manifest does not match its ID.")
    if manifest["recipe"]["embedder"] != embedder.name:
        raise ValueError("The index was built with another embedding model; rebuild it.")
    if manifest["recipe"]["model_id"] != model_id:
        raise ValueError("The champion changed after the index was built; rebuild it.")
    raw = {name: (folder / name).read_bytes() for name in manifest["sha256"]}
    if any(sha256(data) != manifest["sha256"][name] for name, data in raw.items()):
        raise ValueError("Index file was modified.")
    rows = read_jsonl(raw["reviews.jsonl"], "reviews.jsonl")
    vectors = np.frombuffer(raw["vectors.f32"], dtype=np.float32).reshape(manifest["reviews"], manifest["dimension"])
    return ReviewIndex([r["review_id"] for r in rows], [r["text"] for r in rows], vectors, model, embedder, index_id)


def main():
    from relens.ai.embed import Embedder
    from relens.ml.registry import Registry
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--splits", nargs="+", choices=SPLITS, default=SPLITS)
    query = commands.add_parser("query")
    query.add_argument("text")
    query.add_argument("-k", type=int, default=5)
    args = parser.parse_args()
    model, manifest = Registry(args.root).load()
    embedder = Embedder()
    if args.command == "build":
        dataset = load_dataset(args.root, manifest["recipe"]["serving_id"])
        index_id, action = build_index(args.root, dataset, model, manifest["model_id"], embedder, args.splits)
        print(json.dumps({"index_id": index_id, "action": action}))
    else:
        index = load_index(args.root, model, manifest["model_id"], embedder)
        print(json.dumps(index.search(args.text, args.k), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
