"""Search and answer evaluation without a judge model.

python -X utf8 -m relens.ai.evaluate

A hit is relevant when the annotators gave the review the aspect and polarity of the query.
The Dev index and Dev questions choose the scope threshold. The Test index holds only Test
reviews, which the tagging model never saw, and is used for the reported numbers.
The questions were written for this project; they are not logged user queries.
"""
import argparse
import json
from pathlib import Path

import numpy as np

from relens import ROOT
from audit_dataset import write_json
from relens.ai.answer import ExtractiveGenerator, ask
from relens.ai.search import MIN_SIMILARITY, build_index, load_index, scope_similarity
from relens.data import ASPECTS, SENTIMENTS
from relens.text import normalize, strip_accents

K = 10
SYSTEMS = {"bm25": ("bm25", False), "dense": ("dense", False), "hybrid": ("hybrid", False), "hybrid+tags": ("hybrid", True)}


def ranking_scores(relevant):
    """Precision, nDCG and reciprocal rank at K for one ranked list of 0/1 judgements."""
    relevant = np.asarray(relevant, float)
    padded = np.zeros(K)
    padded[:len(relevant)] = relevant[:K]
    discount = 1 / np.log2(np.arange(2, K + 2))
    first = np.flatnonzero(padded)
    return {"precision": float(padded.mean()), "ndcg": float((padded * discount).sum() / discount.sum()),
            "mrr": 1 / (first[0] + 1) if len(first) else 0.0}


def evaluate_search(index, split, cases, accents=True):
    results = {}
    for name, (mode, use_intent) in SYSTEMS.items():
        rows = []
        for case in cases:
            query = case["query"] if accents else strip_accents(case["query"])
            column, polarity = ASPECTS.index(case["aspect"]), SENTIMENTS.index(case["sentiment"])
            hits = index.search(query, K, mode=mode, use_intent=use_intent)["hits"]
            rows.append(ranking_scores([split.sentiment[h["position"], column] == polarity for h in hits]))
        results[name] = {f"{m}@{K}": round(float(np.mean([r[m] for r in rows])), 4) for m in rows[0]}
        results[name]["per_query_precision"] = [r["precision"] for r in rows]
    return results


def paired_interval(a, b, rounds=5000, seed=13):
    """95% bootstrap interval for the mean difference a - b over queries."""
    difference = np.asarray(a) - np.asarray(b)
    rng = np.random.default_rng(seed)
    means = difference[rng.integers(0, len(difference), (rounds, len(difference)))].mean(axis=1)
    return [round(float(v), 4) for v in np.percentile(means, [2.5, 97.5])]


def similarities(index, questions):
    return index.embedder.queries([normalize(q) for q in questions]) @ index.vectors.T


def balanced_accuracy(inside, outside, threshold):
    return float(((inside >= threshold).mean() + (outside < threshold).mean()) / 2)


def choose_threshold(inside, outside):
    grid = np.round(np.arange(0.78, 0.92, 0.005), 3)
    scores = np.array([balanced_accuracy(inside, outside, t) for t in grid])
    best = grid[scores == scores.max()]
    return float(best[len(best) // 2]), float(scores.max())      # middle of the best range


def scope_counts(index, questions, change):
    kept = {}
    for side in ["in", "out"]:
        asked = [change(q) for q in questions[side]]
        kept[side] = sum(index.in_scope(q, s) for q, s in zip(asked, similarities(index, asked), strict=True))
    return {"in_scope_kept": f"{kept['in']}/{len(questions['in'])}",
            "off_topic_refused": f"{len(questions['out']) - kept['out']}/{len(questions['out'])}"}


def evaluate_answers(index, split, questions, generator):
    """Check status, and compare each cited polarity with the annotators' label."""
    position = {rid: i for i, rid in enumerate(split.ids)}
    answered = correct_aspect = correct_polarity = citations = rejected = 0
    for question in questions:
        result = ask(index, question, generator)
        answered += result["status"] == "answered"
        rejected += len(result["rejected_claims"])
        for claim in result["claims"]:
            label = split.sentiment[position[claim["review_id"]], ASPECTS.index(claim["aspect"])]
            citations += 1
            correct_aspect += label >= 0
            correct_polarity += label >= 0 and claim["sentiment"] == SENTIMENTS[label]
    return {"generator": generator.name, "questions": len(questions), "answered": answered, "citations": citations,
            "citation_on_topic": round(int(correct_aspect) / max(citations, 1), 4),
            "citation_polarity_correct": round(int(correct_polarity) / max(citations, 1), 4), "rejected_claims": rejected}


def main():
    from relens.ai.embed import Embedder
    from relens.data import load_dataset
    from relens.ml.registry import Registry
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--claude", action="store_true",
                        help="Also grade the Claude generator; needs credentials and costs money.")
    args = parser.parse_args()
    model, manifest = Registry(args.root).load()
    dataset = load_dataset(args.root, manifest["recipe"]["serving_id"])
    embedder = Embedder()
    indexes = {}
    for split in ["Dev", "Test"]:
        index_id, _ = build_index(args.root, dataset, model, manifest["model_id"], embedder, [split], serve=False)
        indexes[split] = load_index(args.root, model, manifest["model_id"], embedder, index_id)
    cases = json.loads((ROOT / "evals/retrieval.json").read_text(encoding="utf-8"))
    scope = json.loads((ROOT / "evals/scope.json").read_text(encoding="utf-8"))
    report = {"model_id": manifest["model_id"], "embedder": embedder.name, "k": K, "search": {}}
    for split, part in [("Dev", "dev"), ("Test", "test")]:
        chosen = [c for c in cases if c["set"] == part]
        for accents in [True, False]:
            scores = evaluate_search(indexes[split], dataset.splits[split], chosen, accents)
            values = {name: s.pop("per_query_precision") for name, s in scores.items()}
            report["search"][f"{part}{'' if accents else '_no_accents'}"] = {
                "queries": len(chosen), **scores,
                "tags_minus_hybrid_precision_ci95": paired_interval(values["hybrid+tags"], values["hybrid"])}
    inside, outside = (np.array([scope_similarity(s) for s in similarities(indexes["Dev"], scope["dev"][k])])
                       for k in ["in", "out"])
    threshold, dev_score = choose_threshold(inside, outside)
    report["scope"] = {"dev_best_threshold": threshold, "dev_balanced_accuracy": dev_score, "threshold_in_code": MIN_SIMILARITY,
                       **{f"test_{name}": scope_counts(indexes["Test"], scope["test"], change)
                          for name, change in [("accents", lambda q: q), ("no_accents", strip_accents)]}}
    generators = [ExtractiveGenerator()]
    if args.claude:
        from relens.ai.claude import ClaudeGenerator
        generators.append(ClaudeGenerator())
    report["answers"] = [evaluate_answers(indexes["Test"], dataset.splits["Test"], scope["test"]["in"], g) for g in generators]
    write_json(args.root / "reports/ai_evaluation_latest.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
