"""Score one split with the champion and store the result in PostgreSQL.

python -X utf8 -m relens.ml.batch --split Test

One transaction covers the model row, every prediction and the check that SQL and Python
count the same true and false positives. A rerun verifies the stored rows and adds nothing.
"""
import argparse
import json

import psycopg

from relens import ROOT
from audit_dataset import sha256, write_json
from ingest_dataset import json_bytes
from warehouse_db import WarehouseError, connect, migrate
from relens.data import ASPECTS, DETECTION_ASPECTS, SENTIMENTS, load_dataset
from relens.ml.metrics import evaluate
from relens.ml.registry import Registry, RegistryError

COLUMNS = "review_id,aspect,probability,present,sentiment"


def prediction_rows(split, out):
    for i, review_id in enumerate(split.ids):
        for k, aspect in enumerate(DETECTION_ASPECTS):
            present = bool(out["presence"][i, k])
            sentiment = SENTIMENTS[out["sentiment"][i, k]] if present and k < len(ASPECTS) else None
            yield review_id, aspect, round(float(out["probability"][i, k]), 6), present, sentiment


def store(conn, manifest, dataset, split_name, out, fail_before_commit=False):
    split = dataset.splits[split_name]
    model_id = manifest["model_id"]
    rows = sorted(prediction_rows(split, out))
    payload = sha256(json_bytes(rows))
    manifest_hash = sha256(json_bytes(manifest))
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(71017003)")
        if not conn.execute("SELECT 1 FROM core.dataset_snapshot WHERE snapshot_id=%s", (dataset.snapshot_id,)).fetchone():
            raise WarehouseError("The snapshot is not in the warehouse; run scripts/run_de_pipeline.py first.")
        conn.execute("""INSERT INTO ml.model_version(model_id,manifest_sha256,serving_id,snapshot_id)
                        VALUES(%s,%s,%s,%s) ON CONFLICT(model_id) DO NOTHING""",
                     (model_id, manifest_hash, manifest["recipe"]["serving_id"], dataset.snapshot_id))
        stored = conn.execute("SELECT manifest_sha256 FROM ml.model_version WHERE model_id=%s", (model_id,)).fetchone()[0]
        if stored != manifest_hash:
            raise WarehouseError("The warehouse knows this model ID with a different manifest.")
        previous = conn.execute("SELECT payload_sha256 FROM ml.prediction_run WHERE model_id=%s AND split=%s",
                                (model_id, split_name)).fetchone()
        if previous and previous[0] != payload:
            raise WarehouseError("The same model produced different predictions for this split.")
        if not previous:
            conn.execute("INSERT INTO ml.prediction_run(model_id,split,review_count,payload_sha256) VALUES(%s,%s,%s,%s)",
                         (model_id, split_name, len(split), payload))
            with conn.cursor().copy(f"COPY ml.prediction(model_id,{COLUMNS}) FROM STDIN") as copy:
                for row in rows:
                    copy.write_row((model_id, *row))
        saved = conn.execute(f"""SELECT {','.join('p.' + c for c in COLUMNS.split(','))} FROM ml.prediction p
                                 JOIN core.benchmark_review r USING(review_id)
                                 WHERE p.model_id=%s AND r.split=%s""", (model_id, split_name)).fetchall()
        if sorted(saved, key=lambda r: r[:2]) != rows:
            raise WarehouseError("Stored predictions differ from the scored batch.")
        metrics = evaluate(split, out["probability"], out["presence"], out["sentiment"], out["any_sentiment"])
        reconcile(conn, model_id, split_name, metrics)
        if fail_before_commit:
            raise WarehouseError("Simulated failure before commit.")
    return {"status": "PASSED", "action": "REUSED" if previous else "CREATED", "model_id": model_id,
            "split": split_name, "reviews": len(split), "predictions": len(rows),
            "strict_micro_f1": round(metrics["strict_micro_f1"], 4), "sql_matches_python": True}


def reconcile(conn, model_id, split_name, metrics):
    """The SQL mart and the Python evaluator must agree on every integer count."""
    actual = {row[0]: row[1:] for row in conn.execute(
        "SELECT aspect,tp,fp,fn,strict_tp FROM mart.model_aspect_quality WHERE model_id=%s AND split=%s",
        (model_id, split_name))}
    # OTHERS has no sentiment, so its strict count is zero by definition.
    expected = {a: (m["tp"], m["fp"], m["fn"], m.get("strict_tp", 0)) for a, m in metrics["per_aspect"].items()}
    if actual != expected:
        raise WarehouseError("SQL model quality differs from the Python evaluation.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=["Train", "Dev", "Test"], default="Test")
    args = parser.parse_args()
    try:
        model, manifest = Registry().load()
        dataset = load_dataset(serving_id=manifest["recipe"]["serving_id"])
        out = model.predict(dataset.splits[args.split].texts)
        with connect() as conn:
            migrate(conn)
            result = store(conn, manifest, dataset, args.split, out)
    except (psycopg.Error, WarehouseError, RegistryError, OSError) as exc:
        result = {"status": "FAILED", "error_class": type(exc).__name__, "sqlstate": getattr(exc, "sqlstate", None)}
        if isinstance(exc, (WarehouseError, RegistryError)):
            result["error"] = str(exc)
    write_json(ROOT / "reports/batch_scoring_latest.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
