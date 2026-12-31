"""Nạp snapshot UIT-ViSFD thành hai bảng JSONL có truy vết nguồn.

Chạy: python -X utf8 scripts/ingest_dataset.py
Chỉ dùng standard library. Không sửa CSV, manifest hoặc split.
"""
import argparse
import csv
import io
import json
import shutil
import sys
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from audit_dataset import ROOT, SPLITS, parse_labels, run_audit, sha256, write_json
from validate_records import POLICY_VERSION, enforce_policy, partition_records

SCHEMA_VERSION = 2
IDENTITY_VERSION = "reviewlens-source-v1"


class IngestionError(ValueError):
    """Đầu vào không đạt hoặc đầu ra đã tồn tại nhưng không toàn vẹn."""


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def jsonl_bytes(rows):
    # Xuống dòng trong comment được JSON escape; một record vẫn là một dòng JSONL.
    return b"".join(json_bytes(row) for row in rows)


def make_review_id(snapshot_id, split, source_index):
    """Ổn định trong cùng snapshot; không tuyên bố ID bền vững giữa các release."""
    identity = [IDENTITY_VERSION, "UIT-ViSFD", snapshot_id, split, str(source_index)]
    return "rv_" + sha256(json_bytes(identity))


def capture_sources(root, audit):
    """Chụp bytes thực dùng; từ chối nếu file đổi từ lúc audit vừa chạy."""
    raw_manifest = (root / "data" / "source_manifest.json").read_bytes()
    if sha256(raw_manifest) != audit["source_manifest_sha256"]:
        raise IngestionError("Manifest đã thay đổi sau audit; hãy chạy lại với nguồn ổn định.")
    expected = {entry["path"]: entry for entry in audit["observed_files"]}
    captured = {}
    for name in [f"{split}.csv" for split in SPLITS] + ["data-paper.pdf"]:
        relative = f"data/{name}"
        raw = (root / relative).read_bytes()
        if sha256(raw) != expected[relative]["sha256"] or len(raw) != expected[relative]["bytes"]:
            raise IngestionError(f"{relative} đã thay đổi sau audit; không nạp một nguồn khác báo cáo.")
        captured[relative] = raw
    return captured


def build_tables(captured, snapshot_id, accepted_records=None):
    """Một review -> một dòng reviews và nhiều dòng review_labels."""
    reviews, labels = [], []
    for split in SPLITS:
        relative = f"data/{split}.csv"
        raw = captured[relative]
        source_hash = sha256(raw)
        if accepted_records is None:
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
            rows = enumerate(reader, start=1)
        else:
            rows = accepted_records[split]
        for record_number, row in rows:
            review_id = make_review_id(snapshot_id, split, row["index"])
            reviews.append({
                "review_id": review_id,
                "source_snapshot_id": snapshot_id,
                "source_file": relative,
                "source_file_sha256": source_hash,
                "split": split,
                "source_index": row["index"],
                "source_record_number": record_number,
                "comment": row["comment"],
                "content_sha256": sha256(row["comment"].encode("utf-8")),
                "n_star": int(row["n_star"]),
                "date_time_raw": row["date_time"],
                "label_raw": row["label"],
            })
            for position, label in enumerate(parse_labels(row["label"])):
                aspect, separator, sentiment = label.partition("#")
                labels.append({"review_id": review_id, "aspect": aspect,
                               "sentiment": sentiment if separator else None,
                               "label_position": position})
    return reviews, labels


def validate_tables(reviews, labels, audit):
    """Kiểm tra khóa, liên kết và số lượng trước khi công bố dữ liệu."""
    review_ids = {r["review_id"] for r in reviews}
    if len(review_ids) != len(reviews):
        raise IngestionError("review_id trùng; từ chối xuất bảng.")
    review_counts = Counter({s: 0 for s in SPLITS})
    review_counts.update(r["split"] for r in reviews)
    expected_reviews = {s: audit["splits"][s]["rows"] for s in SPLITS}
    if dict(review_counts) != expected_reviews:
        raise IngestionError("Số review theo split không khớp audit.")
    if len(labels) != sum(s["labels_including_others"] for s in audit["splits"].values()):
        raise IngestionError("Số nhãn không khớp audit.")
    keys, by_review = set(), {}
    for label in labels:
        key = (label["review_id"], label["aspect"])
        if label["review_id"] not in review_ids:
            raise IngestionError("Nhãn không tìm thấy review tương ứng (orphan label).")
        if key in keys:
            raise IngestionError("Trùng khóa (review_id, aspect).")
        keys.add(key)
        by_review.setdefault(label["review_id"], []).append(label)
    label_counts = Counter({s: 0 for s in SPLITS})
    for review in reviews:
        assigned = by_review.get(review["review_id"], [])
        reconstructed = ""
        for expected_position, label in enumerate(assigned):
            if label["label_position"] != expected_position:
                raise IngestionError("Thứ tự nhãn không liên tục.")
            aspect, sentiment = label["aspect"], label["sentiment"]
            if aspect == "OTHERS":
                if sentiment is not None:
                    raise IngestionError("OTHERS phải có sentiment null.")
                reconstructed += "{OTHERS};"
            else:
                reconstructed += "{" + aspect + "#" + str(sentiment) + "};"
        if reconstructed != review["label_raw"]:
            raise IngestionError("Nhãn đã tách không khôi phục đúng label_raw.")
        label_counts[review["split"]] += len(assigned)
    for split in SPLITS:
        if label_counts[split] != audit["splits"][split]["labels_including_others"]:
            raise IngestionError(f"Số nhãn {split} không khớp audit.")
    return {"reviews_per_split": dict(review_counts), "labels_per_split": dict(label_counts),
            "unique_review_ids": len(review_ids), "unique_review_aspect_keys": len(keys),
            "orphan_labels": 0, "label_roundtrip_matches": len(reviews)}


@contextmanager
def staging_directory(base, prefix=".staging-"):
    """Thư mục tạm có cùng quyền truy cập như ``base``, luôn được dọn khi thoát.

    Không dùng tempfile.TemporaryDirectory: từ Python 3.12.4 trên Windows, mode 0o700
    thành ACL chỉ owner đọc được; rename giữ nguyên ACL nên build công bố bị khóa với
    tài khoản khác.
    """
    path = base / (prefix + uuid.uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def publish_bundle(root, build_id, files):
    """Chỉ công bố thư mục đầy đủ; không append hay ghi đè bản đã tồn tại."""
    base = root / "data" / "ingested" / f"v{SCHEMA_VERSION}"
    if not base.resolve().is_relative_to(root.resolve()):
        raise IngestionError("Đường dẫn đầu ra nằm ngoài project.")
    base.mkdir(parents=True, exist_ok=True)
    destination = base / build_id

    def verify_existing():
        if destination.is_symlink() or not destination.is_dir():
            raise IngestionError("Đường dẫn build đã tồn tại nhưng không phải thư mục dữ liệu hợp lệ.")
        if {p.name for p in destination.iterdir()} != set(files):
            raise IngestionError("Build có file thiếu/thừa; không tự ghi đè hoặc sửa bản cũ.")
        for name, expected in files.items():
            path = destination / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
                raise IngestionError(f"Build có file không toàn vẹn: {name}; không tự ghi đè.")

    if destination.exists() or destination.is_symlink():
        verify_existing()
        return destination, "REUSED"
    # Ghi xong cả bundle rồi rename thư mục, không công bố từng bảng lẻ.
    with staging_directory(base) as temporary:
        stage = temporary / "bundle"
        stage.mkdir()
        for name, data in files.items():
            (stage / name).write_bytes(data)
        try:
            stage.rename(destination)
        except FileExistsError:
            verify_existing()
            return destination, "REUSED"
    return destination, "CREATED"


def run_ingestion(root=ROOT, fail_on_warn=False, quarantine_invalid=False):
    root = Path(root).resolve()
    attempt = {"status": "FAILED", "schema_version": SCHEMA_VERSION, "published": False}
    try:
        # Chạy audit mới, không tin một JSON báo cáo cũ có sẵn trên đĩa.
        audit = run_audit(root)
        attempt["audit_report_id"] = audit["report_id"]
        attempt["audit_summary"] = audit["summary"]
        enforce_policy(audit, quarantine_invalid=quarantine_invalid, fail_on_warn=fail_on_warn)
        snapshot_id = audit["registered_snapshot_id"]
        captured = capture_sources(root, audit)
        accepted, quarantine, accounting = partition_records(captured, audit)
        reviews, labels = build_tables(captured, snapshot_id, accepted_records=accepted)
        accepted_audit = {"splits": {s: {"rows": n["accepted_records"],
                                        "labels_including_others": n["accepted_label_rows"]}
                                     for s, n in accounting.items()}}
        integrity = validate_tables(reviews, labels, accepted_audit)
        integrity["source_accounting"] = accounting
        integrity["quarantined_records"] = len(quarantine)
        validation = {"policy_version": POLICY_VERSION,
                      "mode": "quarantine" if quarantine_invalid else "strict",
                      "dataset_role": "partial_derived_snapshot" if quarantine else "faithful_snapshot",
                      "benchmark_comparability": "not_same_protocol" if quarantine else "upstream_unverified",
                      "source_audit_status": audit["summary"]["status"],
                      "record_failure_rules_handled": [c["rule"] for c in audit["checks"] if c["status"] == "FAIL"],
                      "source_accounting": accounting, "quarantined_records": len(quarantine),
                      "all_splits_reconciled": all(n["reconciled"] for n in accounting.values())}
        recipe = {"schema_version": SCHEMA_VERSION, "identity_version": IDENTITY_VERSION,
                  "source_snapshot_id": snapshot_id,
                  "source_manifest_sha256": audit["source_manifest_sha256"],
                  "audit_report_id": audit["report_id"],
                  "ingestion_code_sha256": sha256(Path(__file__).read_bytes()),
                  "validation_code_sha256": sha256(Path(__file__).with_name("validate_records.py").read_bytes()),
                  "validation_policy_version": POLICY_VERSION, "validation_mode": validation["mode"]}
        build_id = sha256(json_bytes(recipe))
        files = {"reviews.jsonl": jsonl_bytes(reviews), "review_labels.jsonl": jsonl_bytes(labels),
                 "quarantine.jsonl": jsonl_bytes(quarantine), "validation.json": json_bytes(validation),
                 "audit.json": json_bytes(audit)}
        manifest = {"build_id": build_id, "recipe": recipe, "integrity": integrity,
                    "audit_status": audit["summary"]["status"],
                    "validation": validation,
                    "warning_rules": [c for c in audit["checks"] if c["status"] == "WARN"],
                    "sources": audit["observed_files"],
                    "files": {name: {"bytes": len(data), "sha256": sha256(data)} for name, data in files.items()}}
        files["ingestion_manifest.json"] = json_bytes(manifest)
        destination, action = publish_bundle(root, build_id, files)
        attempt.update({"status": "SUCCESS_WITH_QUARANTINE" if quarantine else "SUCCESS",
                        "validation": validation, "action": action, "published": True,
                        "build_id": build_id, "source_snapshot_id": snapshot_id,
                        "output_directory": destination.relative_to(root).as_posix(), "integrity": integrity})
    except (ValueError, OSError, csv.Error) as exc:
        attempt["error"] = str(exc)
        write_json(root / "reports" / "ingestion_latest.json", attempt)
        raise IngestionError(str(exc)) from exc
    write_json(root / "reports" / "ingestion_latest.json", attempt)
    return attempt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fail-on-warn", action="store_true", help="Chặn cả WARN; mặc định chỉ chặn FAIL.")
    parser.add_argument("--quarantine-invalid", action="store_true", help="Tách lỗi record vào quarantine; vẫn chặn lỗi nguồn/file/định danh.")
    args = parser.parse_args()
    try:
        result = run_ingestion(fail_on_warn=args.fail_on_warn, quarantine_invalid=args.quarantine_invalid)
    except (IngestionError, OSError) as exc:
        print(f"Ingestion failed: {exc}", file=sys.stderr)
        return 1
    print("Result:", result["action"], "| audit:", result["audit_summary"]["status"])
    print("Reviews:", result["integrity"]["reviews_per_split"])
    print("Labels:", result["integrity"]["labels_per_split"])
    print("Quarantined records:", result["integrity"]["quarantined_records"])
    print("Output:", result["output_directory"])
    return 2 if result["integrity"]["quarantined_records"] else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
