"""Compare a fine-tuned PhoBERT with the champion, with training on a rented or free GPU.

python -X utf8 -m relens.ml.phobert export            write tmp/phobert_bundle.zip for the notebook
python -X utf8 -m relens.ml.phobert score FILE.npz    score the predictions that come back

The bundle holds review text, so upload it only to a private place. It has labels for Train
and Dev but not for Test: thresholds, variant and epoch are chosen on Dev here, and the
Test score comes from the same evaluator as the champion's.
"""
import argparse
import json
import unicodedata
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from relens import ROOT
from audit_dataset import sha256, write_json
from ingest_dataset import json_bytes, jsonl_bytes
from relens.data import ASPECTS, DETECTION_ASPECTS, SENTIMENTS, load_dataset
from relens.ml.metrics import bootstrap, evaluate, review_counts
from relens.ml.model import AbsaModel
from relens.ml.registry import Registry
from relens.ml.train import headline, score, without_accents
from relens.privacy import redact
from relens.text import _REPEATED, _SPACE, strip_accents

STYLES = ["written", "plain"]


def clean(text):
    """Like relens.text.normalize, but PhoBERT is a cased model, so capitals stay."""
    return _SPACE.sub(" ", _REPEATED.sub(r"\1", unicodedata.normalize("NFC", redact(text)))).strip()


def export(root, output, segment=None):
    """Segment the text into Vietnamese words, which PhoBERT expects, and pack the bundle."""
    if segment is None:
        from pyvi.ViTokenizer import tokenize as segment
    dataset = load_dataset(root)
    files = {}
    for name, split in dataset.splits.items():
        rows = []
        for i, text in enumerate(split.texts):
            row = {"text": segment(clean(text)), "plain": segment(strip_accents(clean(text)))}
            if name != "Test":
                row |= {"presence": split.presence[i].tolist(), "sentiment": split.sentiment[i].tolist()}
            rows.append(row)
        files[f"{name.lower()}.jsonl"] = jsonl_bytes(rows)
    # Predictions carry this ID, so results for other texts or another row order are refused.
    recipe = {"serving_id": dataset.serving_id, "aspects": ASPECTS, "sentiments": SENTIMENTS,
              "sha256": {n: sha256(raw) for n, raw in files.items()}}
    manifest = {"bundle_id": sha256(json_bytes(recipe)), **recipe, "test_labels_included": False}
    files["phobert_manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            archive.writestr(name, raw)
    write_json(Path(root) / "reports/phobert_bundle.json", manifest)
    return manifest


def read_runs(path, bundle_id, sizes):
    """{(variant, seed): {"dev.detection": array, ...}} after checking origin and shape."""
    path, runs = Path(path), {}
    if path.is_dir():               # an .npz is a ZIP file, and some downloads arrive unpacked
        arrays = {f.relative_to(path).with_suffix("").as_posix(): np.load(f, allow_pickle=False) for f in path.rglob("*.npy")}
    else:
        with np.load(path, allow_pickle=False) as data:
            arrays = {name: data[name] for name in data.files}
    for name, values in arrays.items():
        variant, seed, part = name.split("/")
        runs.setdefault((variant, int(seed)), {})[part] = values
    if not runs:
        raise ValueError("The file has no runs.")
    epochs = len(next(iter(runs.values()))["dev.detection"])
    for key, run in runs.items():
        run["details"] = json.loads(str(run["details"]))
        if run["details"]["bundle_id"] != bundle_id:
            raise ValueError(f"Run {key} was trained on another bundle; export and train again.")
        for split, size in sizes.items():
            shape = (epochs, len(STYLES), size)
            if run[f"{split}.detection"].shape != (*shape, len(DETECTION_ASPECTS)) \
                    or run[f"{split}.sentiment"].shape != (*shape, len(ASPECTS), len(SENTIMENTS)):
                raise ValueError(f"Run {key} has an unexpected number of reviews, epochs or aspects.")
            values = np.concatenate([run[f"{split}.{p}"].ravel() for p in ["detection", "sentiment"]])
            if not (np.isfinite(values).all() and values.min() >= 0 and values.max() <= 1):
                raise ValueError(f"Run {key} has values that are not probabilities.")
    return runs


def decide(split, detection, sentiment, thresholds):
    detection = detection.astype(np.float32)
    presence = detection >= thresholds
    polarity = sentiment.argmax(-1)
    chosen = np.where(presence[:, :len(ASPECTS)], polarity, -1)
    return evaluate(split, detection, presence, chosen, polarity), review_counts(split, presence, chosen)


def tune(split, detection):
    """The champion's own threshold rule, applied to other probabilities."""
    holder = SimpleNamespace(probabilities=lambda _: detection.astype(np.float32))
    return AbsaModel.tune_thresholds(holder, split).thresholds


def choose(runs, dev):
    """Best (variant, epoch) by the champion's selection rule on Dev, averaged over seeds."""
    table, thresholds = {}, {}
    for (variant, seed), run in runs.items():
        for epoch in range(len(run["dev.detection"])):
            detection, sentiment = run["dev.detection"][epoch], run["dev.sentiment"][epoch]
            limits = tune(dev, detection[0])
            strict = [decide(dev, detection[s], sentiment[s], limits)[0]["strict_micro_f1"] for s in range(len(STYLES))]
            thresholds[variant, seed, epoch] = limits
            table.setdefault((variant, epoch), {})[seed] = strict
    mean = {key: np.mean(list(seeds.values())) for key, seeds in table.items()}
    variant, epoch = max(sorted(mean), key=mean.get)
    seeds = table[variant, epoch]
    return variant, epoch, max(sorted(seeds), key=lambda s: np.mean(seeds[s])), table, thresholds


def average(rows):
    return {name: round(float(np.mean([r[name] for r in rows])), 4) for name in rows[0]}


def compare(root, path):
    root = Path(root)
    model, champion = Registry(root).load()
    bundle = json.loads((root / "reports/phobert_bundle.json").read_text(encoding="utf-8"))
    if bundle["serving_id"] != champion["recipe"]["serving_id"]:
        raise ValueError("The champion was trained on another serving build; export the bundle again.")
    dataset = load_dataset(root, bundle["serving_id"])
    dev, test = dataset.splits["Dev"], dataset.splits["Test"]
    runs = read_runs(path, bundle["bundle_id"], {"dev": len(dev), "test": len(test)})
    variant, epoch, best_seed, table, thresholds = choose(runs, dev)

    baseline, baseline_counts = score(model, test)
    baseline_plain = score(model, without_accents(test))[0]
    seeds = {}
    for seed in sorted(s for v, s in runs if v == variant):
        run, limits = runs[variant, seed], thresholds[variant, seed, epoch]
        results = [decide(test, run["test.detection"][epoch, s], run["test.sentiment"][epoch, s], limits)
                   for s in range(len(STYLES))]
        seeds[seed] = {"test": headline(results[0][0]), "test_no_accents": headline(results[1][0]), "metrics": results[0][0],
                       "strict_difference_ci95": bootstrap(results[0][1]["strict"], baseline_counts["strict"])}
    chosen = seeds[best_seed]
    details = runs[variant, best_seed]["details"]
    epochs = details.get("saved_epochs") or list(range(1, details["epochs"] + 1))
    difference = chosen["test"]["strict_micro_f1"] - headline(baseline)["strict_micro_f1"]
    report = {
        "champion_id": champion["model_id"], "bundle_id": bundle["bundle_id"],
        "selected_on_dev": {"variant": variant, "epoch": epochs[epoch]},
        "dev_strict_micro_f1": {f"{v} epoch {epochs[e]}": np.mean(list(s.values()), axis=0).round(4).tolist()       # as in STYLES
                                for (v, e), s in sorted(table.items())},
        "test": {"champion": headline(baseline), "champion_no_accents": headline(baseline_plain),
                 "phobert_mean": average([s["test"] for s in seeds.values()]),
                 "phobert_mean_no_accents": average([s["test_no_accents"] for s in seeds.values()]),
                 "phobert_strict_by_seed": {s: r["test"]["strict_micro_f1"] for s, r in seeds.items()}},
        # Paired over reviews, for the seed that Dev prefers. Zero inside means no clear winner.
        "strict_difference": {"seed": best_seed, "value": round(difference, 4),
                              "ci95": [round(v, 4) for v in chosen["strict_difference_ci95"]]},
        "strict_f1_by_aspect": {a: {"champion": round(baseline["per_aspect"][a]["strict_f1"], 4),
                                    "phobert": round(chosen["metrics"]["per_aspect"][a]["strict_f1"], 4)} for a in ASPECTS},
        "training": [r["details"] for r in runs.values()],
    }
    write_json(root / "reports/phobert_latest.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("export").add_argument("--output", type=Path)
    commands.add_parser("score").add_argument("file", type=Path, help="phobert_predictions.npz, or the folder it was unpacked to")
    args = parser.parse_args()
    if args.command == "export":
        output = args.output or args.root / "tmp/phobert_bundle.zip"
        manifest = export(args.root, output)
        print(json.dumps({"bundle": str(output), "bundle_id": manifest["bundle_id"]}, indent=2))
    else:
        print(json.dumps(compare(args.root, args.file), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
