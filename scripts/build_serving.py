"""Xuất dữ liệu model/dashboard từ một ingestion build đầy đủ, đã kiểm tra.

python -X utf8 scripts/build_serving.py [--ingestion-build <id>]
Không fit preprocessing/model; không sửa nguồn hoặc split.
"""
import argparse
import json
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from audit_dataset import ASPECTS, ROOT, SENTIMENTS, SPLITS, parse_labels, sha256, write_json
from ingest_dataset import json_bytes, jsonl_bytes, make_review_id, validate_tables

SERVING_VERSION = 1
DETECTION_ASPECTS = ASPECTS + ["OTHERS"]


def label_schema():
    """Danh sách lớp cố định theo annotation contract, không học từ Dev/Test."""
    return {
        "version": 1, "detection_aspect_order": DETECTION_ASPECTS,
        "sentiment_aspect_order": ASPECTS, "sentiment_classes": SENTIMENTS,
        "presence": {"0": "not_annotated_as_present", "1": "annotated_as_present"},
        "sentiment_mask": {"0": "aspect_absent_do_not_score_sentiment", "1": "aspect_present_has_sentiment"},
        "others": "Detection only; OTHERS has no sentiment/mask column.",
        "input_columns": ["comment"], "join_key_not_model_feature": "review_id",
        "absent_sentiment": None, "annotation_origin": "dataset_annotation",
        "split_policy": "Keep source Train/Dev/Test. Fit learned preprocessing on Train only; Dev selects configurations; Test final evaluation only.",
        "evaluation_note": "This is a target representation, not a claim to reproduce the paper evaluator. Sentiment scoring with aspect prediction errors remains to be specified.",
    }


def read_jsonl(raw, name):
    rows = []
    if raw and not raw.endswith(b"\n"):
        raise ValueError(f"{name}: file JSONL của pipeline phải kết thúc bằng LF.")
    # Không dùng str.splitlines: U+0085/U+2028 có thể nằm hợp lệ trong comment.
    for line_number, line in enumerate(raw.split(b"\n")[:-1], start=1):
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"{name}:{line_number}: cần JSON object.")
        rows.append(value)
    return rows


def load_ingestion(root, build_id=None):
    """Chỉ chọn một build v2 đầy đủ của snapshot hiện tại; kiểm tra bytes trước đọc."""
    if build_id is None:
        latest = json.loads((root / "reports" / "ingestion_latest.json").read_text(encoding="utf-8"))
        if latest.get("status") != "SUCCESS" or latest.get("published") is not True:
            raise ValueError("Lần ingestion gần nhất không SUCCESS đầy đủ; không tự dùng bản cũ hoặc partial.")
        build_id = latest["build_id"]
        expected_path = f"data/ingested/v2/{build_id}"
        if latest.get("output_directory") != expected_path:
            raise ValueError("Đường dẫn latest không khớp build ID/schema v2.")
    if not isinstance(build_id, str) or not re.fullmatch(r"[0-9a-f]{64}", build_id):
        raise ValueError("Ingestion build ID phải có 64 ký tự hex thường.")
    folder = root / "data" / "ingested" / "v2" / build_id
    if folder.is_symlink() or not folder.resolve().is_relative_to(root.resolve()):
        raise ValueError("Đường dẫn build không hợp lệ.")
    required = {"reviews.jsonl", "review_labels.jsonl", "quarantine.jsonl", "validation.json", "audit.json"}
    if {p.name for p in folder.iterdir()} != required | {"ingestion_manifest.json"}:
        raise ValueError("Ingestion build thiếu/thừa file.")
    manifest_path = folder / "ingestion_manifest.json"
    if manifest_path.is_symlink():
        raise ValueError("Không chấp nhận manifest là symlink.")
    manifest_raw = manifest_path.read_bytes()
    manifest = json.loads(manifest_raw)
    if manifest["build_id"] != build_id or sha256(json_bytes(manifest["recipe"])) != build_id:
        raise ValueError("Recipe/manifest không khớp build ID.")
    if manifest["recipe"]["schema_version"] != 2 or set(manifest["files"]) != required:
        raise ValueError("Không hỗ trợ schema đầu vào này.")
    raw_files = {}
    for name in sorted(required):
        path = folder / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"File đầu vào không hợp lệ: {name}")
        raw = path.read_bytes()
        expected = manifest["files"][name]
        if len(raw) != expected["bytes"] or sha256(raw) != expected["sha256"]:
            raise ValueError(f"File đã thay đổi/không toàn vẹn: {name}")
        raw_files[name] = raw
    validation = json.loads(raw_files["validation.json"])
    audit = json.loads(raw_files["audit.json"])
    if (validation != manifest["validation"] or validation["dataset_role"] != "faithful_snapshot"
            or validation["quarantined_records"] != 0 or not validation["all_splits_reconciled"]
            or raw_files["quarantine.jsonl"] != b"" or audit["summary"]["fail_checks"] != 0
            or audit["summary"]["status"] not in {"PASS", "WARN"}
            or manifest["audit_status"] != audit["summary"]["status"]
            or manifest["recipe"]["audit_report_id"] != audit["report_id"]):
        raise ValueError("Chỉ xuất serving từ build đầy đủ, không có quarantine/FAIL.")
    current_manifest = (root / "data" / "source_manifest.json").read_bytes()
    registered = json.loads(current_manifest)
    if (sha256(current_manifest) != manifest["recipe"]["source_manifest_sha256"]
            or registered["local_snapshot_id"] != manifest["recipe"]["source_snapshot_id"]):
        raise ValueError("Build không thuộc snapshot/manifest nguồn hiện tại.")
    source_paths = {f"data/{s}.csv" for s in SPLITS} | {"data/data-paper.pdf"}
    if len(manifest["sources"]) != 4 or {s["path"] for s in manifest["sources"]} != source_paths:
        raise ValueError("Manifest build thiếu/thừa nguồn.")
    registered_files = {f["path"]: f for f in registered["files"]}
    for source in manifest["sources"]:
        # Tập đường dẫn cố định, không đọc đường dẫn tùy ý từ manifest.
        if source["path"] not in {f"data/{s}.csv" for s in SPLITS} | {"data/data-paper.pdf"}:
            raise ValueError("Đường dẫn nguồn không được hỗ trợ.")
        if any(source[k] != registered_files[source["path"]][k] for k in ["bytes", "sha256"]):
            raise ValueError("Hash nguồn trong build và source manifest không khớp.")
        raw = (root / source["path"]).read_bytes()
        if sha256(raw) != source["sha256"] or len(raw) != source["bytes"]:
            raise ValueError("Nguồn hiện tại khác ingestion build: " + source["path"])
    reviews = read_jsonl(raw_files["reviews.jsonl"], "reviews.jsonl")
    labels = read_jsonl(raw_files["review_labels.jsonl"], "review_labels.jsonl")
    source_hashes = {f["path"]: f["sha256"] for f in manifest["sources"]}
    positions = Counter()
    for review in reviews:
        split = review["split"]
        if split not in SPLITS:
            raise ValueError("Split không được hỗ trợ.")
        position = positions[split]
        positions[split] += 1
        if (review["source_index"] != str(position) or review["source_record_number"] != position + 1
                or review["source_snapshot_id"] != registered["local_snapshot_id"]
                or review["review_id"] != make_review_id(registered["local_snapshot_id"], split, str(position))
                or review["source_file"] != f"data/{split}.csv"
                or review["source_file_sha256"] != source_hashes[review["source_file"]]):
            raise ValueError("Review mất liên kết với định danh/vị trí nguồn.")
        if not isinstance(review["comment"], str) or not review["comment"].strip():
            raise ValueError("Comment không hợp lệ.")
        if review["content_sha256"] != sha256(review["comment"].encode("utf-8")):
            raise ValueError("Hash comment không khớp.")
        parse_labels(review["label_raw"])
    integrity = validate_tables(reviews, labels, audit)
    if any(integrity["reviews_per_split"][s] == 0 for s in SPLITS):
        raise ValueError("Thiếu dữ liệu trong một split.")
    if any(value != manifest["integrity"][key] for key, value in integrity.items()):
        raise ValueError("Số review/nhãn hoặc kết quả toàn vẹn không khớp manifest.")
    return reviews, labels, manifest, sha256(manifest_raw), audit


def make_views(reviews, labels):
    """Chỉ projection/aggregation; không học từ văn bản hoặc phân bố Test."""
    by_review = defaultdict(list)
    for label in labels:
        by_review[label["review_id"]].append(label)
    features = {s: [] for s in SPLITS}
    targets = {s: [] for s in SPLITS}
    lineage, dashboard_reviews, evidence = [], [], []
    support = defaultdict(Counter)
    sentiment_counts = defaultdict(Counter)
    split_counts = Counter()
    for review in reviews:
        rid, split = review["review_id"], review["split"]
        split_counts[split] += 1
        # Whitelist: không xuất rating, date, raw label hoặc split làm feature.
        features[split].append({"review_id": rid, "comment": review["comment"]})
        presence = {aspect: 0 for aspect in DETECTION_ASPECTS}
        sentiments = {aspect: None for aspect in ASPECTS}
        mask = {aspect: 0 for aspect in ASPECTS}
        for label in sorted(by_review[rid], key=lambda item: item["label_position"]):
            aspect, sentiment = label["aspect"], label["sentiment"]
            presence[aspect] = 1
            if aspect != "OTHERS":
                sentiments[aspect] = sentiment
                mask[aspect] = 1
            evidence.append({"review_id": rid, "split": split, "aspect": aspect,
                             "sentiment": sentiment, "label_origin": "dataset_annotation"})
            for group in [split, "All"]:
                support[group][aspect] += 1
                if aspect != "OTHERS":
                    sentiment_counts[(group, aspect)][sentiment] += 1
        targets[split].append({"review_id": rid, "aspect_presence": presence,
                               "sentiments": sentiments, "sentiment_mask": mask})
        lineage.append({key: review[key] for key in ["review_id", "split", "source_index", "source_record_number",
                                                    "source_file", "source_file_sha256", "source_snapshot_id"]})
        dashboard_reviews.append({key: review[key] for key in ["review_id", "split", "comment", "n_star", "date_time_raw"]})
    counts = []
    for split in SPLITS + ["All"]:
        total = sum(split_counts.values()) if split == "All" else split_counts[split]
        for aspect in DETECTION_ASPECTS:
            count = support[split][aspect]
            polarities = None if aspect == "OTHERS" else {s: sentiment_counts[(split, aspect)][s] for s in SENTIMENTS}
            if polarities is not None and sum(polarities.values()) != count:
                raise ValueError("Tổng sentiment không khớp số review có aspect.")
            counts.append({"split": split, "aspect": aspect, "review_count": count, "total_reviews": total,
                           "review_percentage": round(100 * count / total, 6) if total else None,
                           "sentiment_counts": polarities, "label_origin": "dataset_annotation"})
    files = {"label_schema.json": json_bytes(label_schema()), "lineage.jsonl": jsonl_bytes(lineage),
             "dashboard/reviews.jsonl": jsonl_bytes(dashboard_reviews),
             "dashboard/evidence.jsonl": jsonl_bytes(evidence),
             "dashboard/aspect_sentiment_counts.jsonl": jsonl_bytes(counts),
             "dashboard/overview.json": json_bytes({
                 "label_origin": "dataset_annotation", "review_counts": dict(split_counts),
                 "total_reviews": len(reviews), "total_annotations": len(labels),
                 "scope": "Descriptive statistics of this annotated corpus; not model predictions, representative customer sampling or current business performance.",
                 "metadata_limits": {"product_brand_store_columns": False, "reliable_time_series": False,
                                     "date_time_raw": "Display source string only; no relative-date conversion."}})}
    for split in SPLITS:
        if [r["review_id"] for r in features[split]] != [r["review_id"] for r in targets[split]]:
            raise ValueError("Features/targets không khớp thứ tự ID.")
        files[f"model/{split}/features.jsonl"] = jsonl_bytes(features[split])
        files[f"model/{split}/targets.jsonl"] = jsonl_bytes(targets[split])
    return files, {"reviews_per_split": dict(split_counts), "targets_per_split": {s: len(targets[s]) for s in SPLITS},
                   "dashboard_evidence_rows": len(evidence), "dashboard_aggregate_rows": len(counts),
                   "model_input_columns": ["comment"], "join_key": "review_id"}


def publish(root, serving_id, files):
    base = root / "data" / "serving" / f"v{SERVING_VERSION}"
    if not base.resolve().is_relative_to(root.resolve()):
        raise ValueError("Đường dẫn serving nằm ngoài project.")
    base.mkdir(parents=True, exist_ok=True)
    destination = base / serving_id

    def verify_existing():
        if destination.is_symlink() or not destination.is_dir():
            raise ValueError("Serving path không hợp lệ.")
        present = {p.relative_to(destination).as_posix() for p in destination.rglob("*") if p.is_file()}
        if present != set(files) or any(p.is_symlink() for p in destination.rglob("*")):
            raise ValueError("Serving build thiếu/thừa file hoặc có symlink.")
        if any((destination / name).read_bytes() != raw for name, raw in files.items()):
            raise ValueError("Serving build đã thay đổi; không tự ghi đè.")
    if destination.exists() or destination.is_symlink():
        verify_existing()
        return destination, "REUSED"
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=base) as temporary:
        stage = Path(temporary) / "bundle"
        for name, raw in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        try:
            stage.rename(destination)
        except FileExistsError:
            verify_existing()
            return destination, "REUSED"
    return destination, "CREATED"


def run_serving(root=ROOT, ingestion_build=None):
    root = Path(root).resolve()
    latest = {"status": "FAILED", "published": False}
    try:
        reviews, labels, source, manifest_hash, audit = load_ingestion(root, ingestion_build)
        files, counts = make_views(reviews, labels)
        recipe = {"serving_version": SERVING_VERSION, "ingestion_build_id": source["build_id"],
                  "ingestion_manifest_sha256": manifest_hash, "label_schema": label_schema(),
                  "code_sha256": {name: sha256(Path(__file__).with_name(name).read_bytes())
                                  for name in ["build_serving.py", "ingest_dataset.py", "audit_dataset.py"]}}
        serving_id = sha256(json_bytes(recipe))
        manifest = {"serving_id": serving_id, "recipe": recipe, "counts": counts,
                    "source_snapshot_id": source["recipe"]["source_snapshot_id"],
                    "source_audit_report_id": audit["report_id"], "source_audit_summary": audit["summary"],
                    "benchmark_comparability": source["validation"]["benchmark_comparability"],
                    "label_origin": "dataset_annotation", "model_trained": False,
                    "files": {name: {"bytes": len(raw), "sha256": sha256(raw)} for name, raw in files.items()}}
        files["serving_manifest.json"] = json_bytes(manifest)
        folder, action = publish(root, serving_id, files)
        latest.update({"status": "SUCCESS", "published": True, "action": action, "serving_id": serving_id,
                       "ingestion_build_id": source["build_id"], "source_audit_status": audit["summary"]["status"],
                       "output_directory": folder.relative_to(root).as_posix(), "counts": counts})
    except (OSError, ValueError, KeyError, TypeError) as exc:
        latest["error"] = str(exc)
        write_json(root / "reports" / "serving_latest.json", latest)
        raise ValueError(str(exc)) from exc
    write_json(root / "reports" / "serving_latest.json", latest)
    return latest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ingestion-build", help="Pin một ingestion build v2 đầy đủ thay vì dùng latest.")
    args = parser.parse_args()
    try:
        result = run_serving(ingestion_build=args.ingestion_build)
    except (OSError, ValueError) as exc:
        print(f"Serving export failed: {exc}", file=sys.stderr)
        return 1
    print("Result:", result["action"], "| source audit:", result["source_audit_status"])
    print("Counts:", result["counts"])
    print("Output:", result["output_directory"])
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
