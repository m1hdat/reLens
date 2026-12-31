"""Label-free drift checks: compare a batch of texts with the model's Dev profile.

python -X utf8 -m relens.ml.monitor --input texts.jsonl     one {"comment": ...} per line
python -X utf8 -m relens.ml.monitor --split Test

Exit codes: 0 stable, 2 warning, 3 alert. Drift says the input changed, not that the
model is wrong; the follow-up is to label a sample and measure F1.
"""
import argparse
import json
import re
from pathlib import Path

import numpy as np

from relens.text import normalize, strip_accents

MIN_BATCH = 200
WARNING, ALERT = 0.10, 0.25         # usual reading of the population stability index
WORD = re.compile(r"(?u)\b\w+\b")


def psi(expected, actual):
    """Population stability index between two histograms, with a floor for empty bins."""
    e = np.maximum(np.asarray(expected, float) / max(np.sum(expected), 1), 1e-3)
    a = np.maximum(np.asarray(actual, float) / max(np.sum(actual), 1), 1e-3)
    return float(np.sum((a - e) * np.log(a / e)))


def signals(model, texts):
    channel = model.config.channels[0]
    vocabulary = model.vectorizers[channel].vocabulary_
    words = [WORD.findall(normalize(t)) for t in texts]
    out = model.predict(texts)
    return {
        "length": np.array([len(w) for w in words]),
        "unknown_share": np.array([np.mean([x not in vocabulary for x in w]) if w else 1.0 for w in words]),
        "no_accent_share": float(np.mean([strip_accents(t) == t for t in texts])),
        "aspects_per_review": out["presence"].sum(1),
        "aspect_rate": out["presence"].mean(0),
    }


def reference_profile(model, texts):
    s = signals(model, texts)
    # Repeated quantiles would create empty bins, for example with many zero values.
    edges = {name: np.unique(np.quantile(s[name], np.linspace(0, 1, 11)[1:-1])).tolist()
             for name in ["length", "unknown_share"]}
    return {"reviews": len(texts), "edges": edges, "labels_order": "DETECTION_ASPECTS",
            "histogram": {name: histogram(s[name], edges[name]) for name in edges}
            | {"aspects_per_review": count_histogram(s["aspects_per_review"])},
            "no_accent_share": s["no_accent_share"], "aspect_rate": s["aspect_rate"].tolist()}


def histogram(values, edges):
    return np.bincount(np.searchsorted(edges, values, side="right"), minlength=len(edges) + 1).tolist()


def count_histogram(values, top=6):
    return np.bincount(np.minimum(values, top), minlength=top + 1).tolist()


def compare(model, profile, texts):
    if len(texts) < MIN_BATCH:
        return {"status": "TOO_SMALL", "reviews": len(texts), "minimum": MIN_BATCH, "checks": {}}
    s = signals(model, texts)
    checks = {name: psi(profile["histogram"][name], histogram(s[name], profile["edges"][name]))
              for name in ["length", "unknown_share"]}
    checks["aspects_per_review"] = psi(profile["histogram"]["aspects_per_review"], count_histogram(s["aspects_per_review"]))
    checks["no_accent_share"] = abs(s["no_accent_share"] - profile["no_accent_share"])
    checks["aspect_rate"] = float(np.abs(s["aspect_rate"] - np.array(profile["aspect_rate"])).max())
    worst = max(checks.values())
    status = "ALERT" if worst >= ALERT else "WARNING" if worst >= WARNING else "STABLE"
    return {"status": status, "reviews": len(texts), "checks": {k: round(v, 4) for k, v in checks.items()},
            "thresholds": {"warning": WARNING, "alert": ALERT}}


def main():
    from relens import ROOT
    from audit_dataset import write_json
    from relens.data import load_dataset
    from relens.ml.registry import Registry
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path)
    source.add_argument("--split", choices=["Train", "Dev", "Test"])
    args = parser.parse_args()
    model, manifest = Registry().load()
    if args.split:
        texts = load_dataset().splits[args.split].texts
    else:
        texts = [json.loads(line)["comment"] for line in args.input.read_text(encoding="utf-8").split("\n") if line.strip()]
    report = {"model_id": manifest["model_id"], **compare(model, manifest["reference_profile"], texts)}
    write_json(ROOT / "reports/drift_latest.json", report)
    print(json.dumps(report, indent=2))
    return {"STABLE": 0, "TOO_SMALL": 2, "WARNING": 2, "ALERT": 3}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
