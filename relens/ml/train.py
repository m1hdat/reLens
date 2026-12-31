"""Train the ablation ladder, select on Dev, score Test once, publish and gate.

python -X utf8 -m relens.ml.train [--no-promote]

Train fits every weight. Dev picks the thresholds and the configuration. Test is read
only after the choice is made, and the promotion gate never looks at it.
"""
import argparse
import json
import platform
import time
from dataclasses import asdict

import numpy as np
import sklearn

from relens import ROOT
from audit_dataset import sha256, write_json
from relens.data import ASPECTS, DETECTION_ASPECTS, SENTIMENTS, cross_split_test_duplicates, load_dataset
from relens.ml.metrics import bootstrap, evaluate, review_counts
from relens.ml.model import AbsaModel, Config
from relens.ml.monitor import reference_profile
from relens.ml.registry import Registry
from relens.text import strip_accents

# Each step adds one idea to the previous one, so its effect can be read off directly.
LADDER = [
    Config("word", channels=("word",), accent_augmentation=False, focus_clause=False),
    Config("word+plain", accent_augmentation=False, focus_clause=False),
    Config("word+plain+augment", focus_clause=False),
    Config("word+plain+augment+focus"),
]
CODE = ["text.py", "data.py", "ml/model.py"]
HEADLINE = ["detection_micro_f1", "detection_macro_f1", "strict_micro_f1", "strict_macro_f1",
            "sentiment_accuracy", "sentiment_macro_f1", "calibration_error"]
# A candidate may be this much worse than the champion on Dev before the gate refuses it.
TOLERANCE = {"strict_micro_f1": 0.002, "strict_micro_f1_no_accents": 0.005}
ASPECT_TOLERANCE, ASPECT_MIN_SUPPORT = 0.03, 50


def without_accents(split):
    return type(split)(split.ids, [strip_accents(t) for t in split.texts], split.presence, split.sentiment)


def score(model, split):
    out = model.predict(split.texts)
    metrics = evaluate(split, out["probability"], out["presence"], out["sentiment"], out["any_sentiment"])
    return metrics, review_counts(split, out["presence"], out["sentiment"])


def majority_metrics(train, split):
    """Predict every aspect seen in at least half of Train, with its most common sentiment."""
    presence = np.tile(train.presence.mean(0) >= 0.5, (len(split), 1))
    common = np.array([np.bincount(train.sentiment[train.sentiment[:, a] >= 0, a], minlength=3).argmax()
                       for a in range(len(ASPECTS))])
    any_sentiment = np.tile(common, (len(split), 1))
    sentiment = np.where(presence[:, :len(ASPECTS)], any_sentiment, -1)
    return evaluate(split, np.tile(train.presence.mean(0), (len(split), 1)), presence, sentiment, any_sentiment)


def headline(metrics):
    return {k: round(metrics[k], 4) for k in HEADLINE}


def recipe_for(dataset, config):
    return {"schema_version": 1, "serving_id": dataset.serving_id, "config": asdict(config),
            "libraries": {"python": ".".join(platform.python_version_tuple()[:2]),
                          "scikit-learn": sklearn.__version__, "numpy": np.__version__},
            "code_sha256": {name: sha256((ROOT / "relens" / name).read_bytes()) for name in CODE}}


def gate(candidate, champion, floor):
    """Reasons to refuse promotion, from Dev metrics only; an empty list means promote."""
    reasons = []
    if candidate["strict_micro_f1"] <= floor["strict_micro_f1"]:
        reasons.append("not better than the majority baseline")
    if champion is None:
        return reasons
    for name, allowed in TOLERANCE.items():
        if candidate[name] < champion[name] - allowed:
            reasons.append(f"{name} fell from {champion[name]:.4f} to {candidate[name]:.4f}")
    for aspect in ASPECTS:
        old, new = champion["per_aspect"][aspect], candidate["per_aspect"][aspect]
        if old["support"] >= ASPECT_MIN_SUPPORT and new["strict_f1"] < old["strict_f1"] - ASPECT_TOLERANCE:
            reasons.append(f"{aspect} strict F1 fell from {old['strict_f1']:.4f} to {new['strict_f1']:.4f}")
    return reasons


def train(root=ROOT, ladder=LADDER, promote=True, jobs=4, log=print):
    dataset = load_dataset(root)
    fit, dev, test = (dataset.splits[s] for s in ["Train", "Dev", "Test"])
    dev_plain = without_accents(dev)
    floor = majority_metrics(fit, dev)
    report = {"serving_id": dataset.serving_id, "majority_dev": headline(floor), "ablation": []}
    best = None
    for config in ladder:
        started = time.monotonic()
        model = AbsaModel.fit(fit, config, jobs=jobs).tune_thresholds(dev)
        metrics, _ = score(model, dev)
        plain_metrics, _ = score(model, dev_plain)
        metrics["strict_micro_f1_no_accents"] = plain_metrics["strict_micro_f1"]
        # Users type with and without accents; the corpus has almost only the first kind.
        selection = (metrics["strict_micro_f1"] + plain_metrics["strict_micro_f1"]) / 2
        report["ablation"].append({"name": config.name, "selection_score": round(selection, 4), "dev": headline(metrics),
                                   "dev_no_accents": headline(plain_metrics), "seconds": round(time.monotonic() - started, 1)})
        log(f"{config.name:26} Dev strict {metrics['strict_micro_f1']:.4f} | no accents {plain_metrics['strict_micro_f1']:.4f}")
        if best is None or selection > best[0]:
            best = (selection, config, model, metrics)
    _, config, model, dev_metrics = best

    registry = Registry(root)
    test_metrics, counts = score(model, test)
    duplicates = cross_split_test_duplicates(root, dataset)
    kept = [i for i, rid in enumerate(test.ids) if rid not in duplicates]
    report["test"] = {
        **headline(test_metrics),
        "strict_micro_f1_ci95": bootstrap(counts["strict"]), "detection_micro_f1_ci95": bootstrap(counts["detection"]),
        "no_accents": headline(score(model, without_accents(test))[0]),
        "without_near_duplicates": {"removed": len(test) - len(kept), **headline(score(model, test.take(kept))[0])},
        "majority": headline(majority_metrics(fit, test)),
    }
    details = {"snapshot_id": dataset.snapshot_id, "labels": DETECTION_ASPECTS, "sentiments": SENTIMENTS,
               "dev_metrics": dev_metrics, "test_metrics": test_metrics, "test_summary": report["test"],
               "reference_profile": reference_profile(model, dev.texts)}
    model_id, action = registry.publish(model, recipe_for(dataset, config), details)
    champion_id = registry.champion_id()
    champion = registry.manifest(champion_id) if champion_id else None
    comparable = champion is not None and champion["recipe"]["serving_id"] == dataset.serving_id
    reasons = gate(dev_metrics, champion["dev_metrics"] if comparable else None, floor)
    if champion_id == model_id:
        decision = "UNCHANGED"
    elif reasons:
        decision = "REFUSED"
        registry.record("refused", model_id=model_id, champion_id=champion_id, reasons=reasons)
    elif not promote:
        decision = "ELIGIBLE"
    else:
        decision = "PROMOTED"
        registry.promote(model_id, "passed the Dev gate" if comparable else "first model for this serving build")
    report.update(selected=config.name, model_id=model_id, publish=action, decision=decision, gate_reasons=reasons)
    write_json(root / "reports/ml_training_latest.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-promote", action="store_true", help="Publish the model but keep the current champion.")
    args = parser.parse_args()
    print(json.dumps(train(promote=not args.no_promote), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
