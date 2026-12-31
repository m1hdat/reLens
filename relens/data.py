"""Read model features and targets from one hash-verified serving build."""
import json
import re
from dataclasses import dataclass

import numpy as np

from relens import ROOT
from audit_dataset import ASPECTS, SENTIMENTS, SPLITS, sha256
from build_serving import DETECTION_ASPECTS, read_jsonl
from ingest_dataset import json_bytes

__all__ = ["ASPECTS", "DETECTION_ASPECTS", "SENTIMENTS", "SPLITS", "Dataset", "Split",
           "cross_split_test_duplicates", "load_dataset"]


@dataclass(frozen=True)
class Split:
    ids: list
    texts: list
    presence: np.ndarray    # reviews x 11, 1 = annotated as present
    sentiment: np.ndarray   # reviews x 10, index into SENTIMENTS; -1 = aspect absent

    def __len__(self):
        return len(self.ids)

    def take(self, index):
        index = np.asarray(index, dtype=int)
        return Split([self.ids[i] for i in index], [self.texts[i] for i in index],
                     self.presence[index], self.sentiment[index])


@dataclass(frozen=True)
class Dataset:
    serving_id: str
    snapshot_id: str
    ingestion_build_id: str
    splits: dict


def build_split(features, targets):
    if [f["review_id"] for f in features] != [t["review_id"] for t in targets]:
        raise ValueError("Features and targets are not aligned by review_id.")
    presence = np.array([[t["aspect_presence"][a] for a in DETECTION_ASPECTS] for t in targets], dtype=np.int8)
    sentiment = np.array([[-1 if t["sentiments"][a] is None else SENTIMENTS.index(t["sentiments"][a])
                           for a in ASPECTS] for t in targets], dtype=np.int8)
    if not np.array_equal(sentiment >= 0, presence[:, :len(ASPECTS)] == 1):
        raise ValueError("Sentiment mask disagrees with aspect presence.")
    return Split([f["review_id"] for f in features], [f["comment"] for f in features], presence, sentiment)


def load_dataset(root=ROOT, serving_id=None):
    if serving_id is None:
        latest = json.loads((root / "reports/serving_latest.json").read_text(encoding="utf-8"))
        if latest.get("status") != "SUCCESS":
            raise ValueError("The latest serving export did not succeed; run scripts/run_pipeline.py.")
        serving_id = latest["serving_id"]
    if not re.fullmatch(r"[0-9a-f]{64}", serving_id):
        raise ValueError("A serving ID has 64 lowercase hex characters.")
    folder = root / "data/serving/v1" / serving_id
    manifest = json.loads((folder / "serving_manifest.json").read_bytes())
    if manifest["serving_id"] != serving_id or sha256(json_bytes(manifest["recipe"])) != serving_id:
        raise ValueError("Serving manifest does not match its ID.")

    def rows(name):
        raw = (folder / name).read_bytes()
        if sha256(raw) != manifest["files"][name]["sha256"]:
            raise ValueError("Serving file was modified: " + name)
        return read_jsonl(raw, name)

    splits = {s: build_split(rows(f"model/{s}/features.jsonl"), rows(f"model/{s}/targets.jsonl")) for s in SPLITS}
    return Dataset(serving_id, manifest["source_snapshot_id"], manifest["recipe"]["ingestion_build_id"], splits)


def cross_split_test_duplicates(root, dataset):
    """Test review IDs that the source audit paired with a Train or Dev review."""
    audit = json.loads((root / "data/ingested/v2" / dataset.ingestion_build_id / "audit.json").read_bytes())
    found = set()
    for pairs in audit["duplicates"]["pairs"].values():
        for pair in pairs:
            sides = [pair["left"], pair["right"]]
            if {s["split"] for s in sides} != {"Test"}:
                found |= {int(s["source_index"]) for s in sides if s["split"] == "Test"}
    # source_index equals the row position inside a split; ingestion verifies this.
    return {dataset.splits["Test"].ids[i] for i in found}
