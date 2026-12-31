"""Evaluation protocol for aspect-based sentiment.

detection   an aspect is mentioned or not; ten aspects, OTHERS reported apart
strict      the (aspect, sentiment) pair must be right, so detection errors count too
sentiment   polarity only, on aspects that annotators marked as present

These definitions are this project's own. The paper does not specify its evaluator in
enough detail to claim that the numbers are directly comparable.
"""
import numpy as np

from relens.data import ASPECTS, DETECTION_ASPECTS, SENTIMENTS

N = len(ASPECTS)


def f1(tp, fp, fn):
    total = 2 * tp + fp + fn
    return float(2 * tp / total) if total else 0.0


def review_counts(split, presence, sentiment):
    """Per-review tp, fp, fn for both tasks; bootstrap resamples these rows."""
    gold = split.presence[:, :N].astype(bool)
    pred = np.asarray(presence)[:, :N].astype(bool)
    right = gold & pred & (np.asarray(sentiment) == split.sentiment)
    detection = np.stack([(gold & pred).sum(1), (pred & ~gold).sum(1), (gold & ~pred).sum(1)], axis=1)
    strict = np.stack([right.sum(1), (pred & ~right).sum(1), (gold & ~right).sum(1)], axis=1)
    return {"detection": detection, "strict": strict}


def expected_calibration_error(probability, gold, bins=10):
    probability, gold = np.ravel(probability), np.ravel(gold)
    which = np.minimum((probability * bins).astype(int), bins - 1)
    error = 0.0
    for b in range(bins):
        inside = which == b
        if inside.any():
            error += inside.mean() * abs(probability[inside].mean() - gold[inside].mean())
    return float(error)


def evaluate(split, probability, presence, sentiment, gold_aspect_sentiment):
    """``sentiment`` is scored where predicted; ``gold_aspect_sentiment`` for every aspect."""
    presence = np.asarray(presence).astype(bool)
    gold = split.presence.astype(bool)
    per_aspect = {}
    for k, aspect in enumerate(DETECTION_ASPECTS):
        tp = int((gold[:, k] & presence[:, k]).sum())
        fp = int((~gold[:, k] & presence[:, k]).sum())
        fn = int((gold[:, k] & ~presence[:, k]).sum())
        row = {"support": tp + fn, "tp": tp, "fp": fp, "fn": fn, "detection_f1": f1(tp, fp, fn)}
        if k < N:
            strict_tp = int((gold[:, k] & presence[:, k] & (sentiment[:, k] == split.sentiment[:, k])).sum())
            row.update(strict_tp=strict_tp, strict_f1=f1(strict_tp, tp + fp - strict_tp, tp + fn - strict_tp))
        per_aspect[aspect] = row
    counts = review_counts(split, presence, sentiment)
    mask = split.sentiment >= 0
    truth, guess = split.sentiment[mask], np.asarray(gold_aspect_sentiment)[mask]
    polarity = [f1(int(((truth == c) & (guess == c)).sum()), int(((truth != c) & (guess == c)).sum()),
                   int(((truth == c) & (guess != c)).sum())) for c in range(len(SENTIMENTS))]
    return {
        "reviews": len(split),
        "detection_micro_f1": f1(*counts["detection"].sum(0)),
        "detection_macro_f1": float(np.mean([per_aspect[a]["detection_f1"] for a in ASPECTS])),
        "strict_micro_f1": f1(*counts["strict"].sum(0)),
        "strict_macro_f1": float(np.mean([per_aspect[a]["strict_f1"] for a in ASPECTS])),
        "sentiment_accuracy": float((truth == guess).mean()) if mask.any() else 0.0,
        "sentiment_macro_f1": float(np.mean(polarity)),
        "sentiment_f1": dict(zip(SENTIMENTS, polarity, strict=True)),
        "calibration_error": expected_calibration_error(np.asarray(probability)[:, :N], gold[:, :N]),
        "per_aspect": per_aspect,
    }


def _micro(counts):
    return 2 * counts[..., 0] / np.maximum(2 * counts[..., 0] + counts[..., 1] + counts[..., 2], 1)


def bootstrap(counts, other=None, rounds=2000, seed=13):
    """95% interval of micro-F1, or of the paired difference ``counts - other``.

    Reviews are the resampling unit because labels inside one review are correlated.
    """
    rng = np.random.default_rng(seed)
    n = len(counts)
    values = np.empty(rounds)
    for r in range(rounds):
        weight = np.bincount(rng.integers(0, n, n), minlength=n)
        values[r] = _micro(weight @ counts) - (0 if other is None else _micro(weight @ other))
    low, high = np.percentile(values, [2.5, 97.5])
    return [float(low), float(high)]
