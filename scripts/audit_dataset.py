"""Kiểm kê nguồn bằng Python standard library; không sửa CSV."""
import csv
import hashlib
import io
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from audit_profile import profile_labels, profile_text

ROOT = Path(__file__).resolve().parent.parent
COLUMNS = ["index", "comment", "n_star", "date_time", "label"]
ASPECTS = ["BATTERY", "CAMERA", "DESIGN", "FEATURES", "GENERAL",
           "PERFORMANCE", "PRICE", "SCREEN", "SER&ACC", "STORAGE"]
SENTIMENTS = ["Positive", "Neutral", "Negative"]
VALID_LABELS = {f"{a}#{s}" for a in ASPECTS for s in SENTIMENTS} | {"OTHERS"}
SPLITS = ["Train", "Dev", "Test"]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def write_text_atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(value.encode("utf-8"))
    os.replace(temporary, path)


def write_json(path, value):
    write_text_atomic(path, json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def parse_labels(value):
    """Chấp nhận đúng cú pháp nguồn; không tự sửa nhãn lạ."""
    labels = re.findall(r"\{([^{}]+)\};", value)
    if not labels or "".join("{" + x + "};" for x in labels) != value:
        raise ValueError("invalid_label_syntax")
    if any(x not in VALID_LABELS for x in labels):
        raise ValueError("unknown_label")
    aspects = [x.split("#")[0] for x in labels]
    if len(aspects) != len(set(aspects)):
        raise ValueError("repeated_aspect")
    return labels


def date_kind(value):
    # Chỉ phân loại; không quy đổi thời gian tương đối thành ngày tuyệt đối.
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", value):
        try:
            datetime.strptime(value, "%d/%m/%Y")
            return "absolute_day_month_year"
        except ValueError:
            return "invalid_calendar_date"
    if re.fullmatch(r"\d+\s+(phút|giờ|ngày|tuần|tháng|năm)\s+trước", value):
        return "relative_unresolved"
    return "unrecognized"


def audit_file(path, split, raw=None):
    raw = path.read_bytes() if raw is None else raw
    # csv đọc đúng trường nhiều dòng nằm trong dấu ngoặc kép.
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if reader.fieldnames != COLUMNS:
        raise ValueError(f"{path.name}: expected columns {COLUMNS}, got {reader.fieldnames}")
    rows = list(reader)
    errors, warnings = [], []
    missing = Counter({k: 0 for k in COLUMNS})
    blank = Counter({k: 0 for k in COLUMNS})
    labels, stars, dates = Counter(), Counter(), Counter()
    indexes, records, label_sets = [], [], []
    if not rows:
        errors.append({"split": split, "reason": "empty_dataset"})
    for row_number, row in enumerate(rows, start=1):
        ref = {"split": split, "row_number": row_number, "source_index": row.get("index")}
        if None in row or any(row.get(k) is None for k in COLUMNS):
            errors.append({**ref, "reason": "csv_field_count"})
        for key in COLUMNS:
            value = row.get(key)
            missing[key] += value is None or value == ""
            blank[key] += value is not None and value != "" and not value.strip()
            if value is None or not value.strip():
                errors.append({**ref, "reason": "missing_or_blank_" + key})
        indexes.append(row.get("index"))
        if row.get("index") != str(row_number - 1):
            errors.append({**ref, "reason": "nonsequential_index"})
        comment = row.get("comment") or ""
        if row.get("n_star") not in {"1", "2", "3", "4", "5"}:
            errors.append({**ref, "reason": "invalid_rating"})
        stars[row.get("n_star") or "<missing>"] += 1
        kind = date_kind(row.get("date_time") or "")
        dates[kind] += 1
        if kind in {"invalid_calendar_date", "unrecognized"}:
            warnings.append({**ref, "reason": "date_" + kind})
        if "\ufffd" in comment:
            warnings.append({**ref, "reason": "unicode_replacement_character"})
        try:
            parsed = parse_labels(row.get("label") or "")
            label_sets.append(parsed)
            labels.update(parsed)
        except ValueError as exc:
            errors.append({**ref, "reason": str(exc)})
        records.append({**ref, "comment": comment})
    stats = {
        "rows": len(rows), "columns": reader.fieldnames, "empty_fields": dict(missing),
        "whitespace_only_fields": dict(blank), "rating_counts": dict(stars),
        "date_counts": dict(dates), "label_counts": dict(labels),
        "labels_including_others": sum(labels.values()),
        "sentiment_labels": sum(v for k, v in labels.items() if k != "OTHERS"),
        "duplicate_index_count": len(indexes) - len(set(indexes)),
        "errors": errors, "warnings": warnings,
        "text_profile": profile_text([r["comment"] for r in records]),
        "label_profile": profile_labels(label_sets, ASPECTS, SENTIMENTS, len(rows)),
    }
    return stats, records, {"path": f"data/{path.name}", "split": split,
                            "bytes": len(raw), "sha256": sha256(raw), "rows": len(rows)}


def normalized_text(text):
    """Chỉ dùng để dò trùng; không ghi trở lại comment."""
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def duplicate_audit(records):
    exact, normalized, token_pairs = [], [], []
    raw_seen, norm_seen = defaultdict(list), defaultdict(list)
    token_sets = [set(re.findall(r"\w+", normalized_text(r["comment"]))) for r in records]
    frequency = Counter(token for tokens in token_sets for token in tokens)
    postings = defaultdict(list)

    def pair(i, j, score=None):
        result = {"left": {k: v for k, v in records[j].items() if k != "comment"},
                  "right": {k: v for k, v in records[i].items() if k != "comment"}}
        if score is not None:
            result["jaccard"] = round(score, 6)
        return result

    # Prefix filter theo thứ tự token toàn cục để giảm ứng viên, sau đó tính
    # Jaccard chính xác. Không dùng nhãn và không thay đổi split.
    for i, record in enumerate(records):
        text = record["comment"]
        norm = normalized_text(text)
        for j in raw_seen[text]:
            exact.append(pair(i, j))
        for j in norm_seen[norm]:
            if text != records[j]["comment"]:
                normalized.append(pair(i, j))
        raw_seen[text].append(i)
        norm_seen[norm].append(i)
        tokens = token_sets[i]
        if len(tokens) < 5:
            continue
        ordered = sorted(tokens, key=lambda t: (frequency[t], t))
        prefix = ordered[:len(tokens) - (9 * len(tokens) + 9) // 10 + 1]
        candidates = {j for token in prefix for j in postings[token]}
        for j in sorted(candidates):
            other = token_sets[j]
            if 10 * min(len(tokens), len(other)) < 9 * max(len(tokens), len(other)):
                continue
            intersection, union = len(tokens & other), len(tokens | other)
            if 10 * intersection >= 9 * union:
                if norm != normalized_text(records[j]["comment"]):
                    token_pairs.append(pair(i, j, intersection / union))
        for token in prefix:
            postings[token].append(i)
    categories = {"exact": exact, "normalized_only": normalized,
                  "token_jaccard_only": token_pairs}
    return {
        "policy": {
            "normalized": "Unicode NFC + casefold + collapse whitespace; audit only",
            "near": "word-token set Jaccard >= 0.90; both have >= 5 unique tokens",
            "limitations": "Ignores token order, frequency, punctuation and emoji in token comparison; excludes short texts from Jaccard; not semantic deduplication. No rows removed or splits changed.",
        },
        "counts": {key: {"pairs": len(pairs), "cross_split_pairs": sum(
            p["left"]["split"] != p["right"]["split"] for p in pairs)}
            for key, pairs in categories.items()},
        "pairs": categories,
    }


def check_manifest(path, files):
    """Đăng ký snapshot local lần đầu; không tự cập nhật khi nguồn đổi."""
    version = "sha256:" + sha256(json.dumps(files, sort_keys=True).encode("utf-8"))
    if path.exists():
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest["files"] != files or manifest["local_snapshot_id"] != version:
            raise ValueError("Nguồn khác source_manifest.json. Giữ manifest cũ; cần xác minh và đăng ký snapshot mới riêng.")
        return manifest
    manifest = {
        "manifest_version": 1, "dataset_name": "UIT-ViSFD",
        "local_snapshot_id": version, "files": files,
        "provenance": {"supplied_by": "user", "upstream_url": None,
                       "upstream_release_or_commit": None, "collection_timestamp": None,
                       "license_file": None, "official_version_verified": False,
                       "license_note": "Paper states freely available for research; redistribution rights unverified."},
        "policy": "Existing CSV files are immutable source snapshots. Keep Train/Dev/Test assignments. Do not overwrite this manifest to hide source changes.",
    }
    write_json(path, manifest)
    return manifest


def compare_paper(stats, reference):
    differences = []
    for split in SPLITS:
        if split not in stats:
            continue
        actual = stats[split]
        for key in ["rows", "sentiment_labels"]:
            expected_key = "rows" if key == "rows" else "table2_aspects"
            expected = reference["splits"][split][expected_key]
            observed = actual[key]
            if observed != expected:
                differences.append({"split": split, "field": expected_key,
                                    "paper": expected, "csv": observed})
        for aspect in ASPECTS:
            for sentiment, expected in zip(SENTIMENTS, reference["table3"][split][aspect]):
                key = f"{aspect}#{sentiment}"
                observed = actual["label_counts"].get(key, 0)
                if observed != expected:
                    differences.append({"split": split, "field": key,
                                        "paper": expected, "csv": observed})
        for sentiment, printed in zip(reference["sentiment_order"], reference["table3_printed_sentiment_totals"][split]):
            observed = actual["label_profile"]["sentiment_counts"][sentiment]
            if observed != printed:
                differences.append({"split": split, "field": f"Table3/printed_total/{sentiment}",
                                    "paper": printed, "csv": observed})
    if len(stats) == len(SPLITS):
        for aspect, printed in reference["table3_printed_aspect_totals"].items():
            observed = sum(s["label_profile"]["aspect_support"][aspect]["present"] for s in stats.values())
            if observed != printed:
                differences.append({"split": "All", "field": f"Table3/printed_total/{aspect}",
                                    "paper": printed, "csv": observed})
    return differences


def run_audit(root):
    """Luôn trả về báo cáo cho lỗi nguồn/CSV dự kiến; không sửa manifest."""
    from audit_quality import paper_internal_checks, quality_checks, validate_reference

    root = Path(root)
    stats, records, observed = {}, [], []
    source_issues, input_errors, reference_errors = [], [], []
    manifest_path = root / "data" / "source_manifest.json"
    manifest = {}
    manifest_hash = None
    try:
        manifest_raw = manifest_path.read_bytes()
        manifest_hash = sha256(manifest_raw)
        manifest = json.loads(manifest_raw.decode("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("Manifest phải là JSON object.")
        expected_paths = {f"data/{s}.csv" for s in SPLITS} | {"data/data-paper.pdf"}
        entries = manifest["files"]
        if not isinstance(entries, list) or {e["path"] for e in entries} != expected_paths or len(entries) != 4:
            raise ValueError("Manifest phải có đúng 3 CSV và paper, không lặp đường dẫn.")
        if manifest["manifest_version"] != 1 or manifest["dataset_name"] != "UIT-ViSFD":
            raise ValueError("Manifest version/dataset không hỗ trợ.")
        expected_id = "sha256:" + sha256(json.dumps(entries, sort_keys=True).encode("utf-8"))
        if manifest["local_snapshot_id"] != expected_id:
            raise ValueError("Snapshot ID không khớp nội dung manifest.")
        expected = {e["path"]: e for e in entries}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        source_issues.append({"path": "data/source_manifest.json", "reason": str(exc)})
        if not isinstance(manifest, dict):
            manifest = {}
        expected = {}

    for name in [f"{s}.csv" for s in SPLITS] + ["data-paper.pdf"]:
        relative = f"data/{name}"
        path = root / relative
        try:
            raw = path.read_bytes()
        except OSError as exc:
            source_issues.append({"path": relative, "reason": str(exc)})
            if path.suffix == ".csv":
                input_errors.append({"path": relative, "reason": "file_unreadable"})
            continue
        actual = {"path": relative, "bytes": len(raw), "sha256": sha256(raw)}
        observed.append(actual)
        registered = expected.get(relative)
        if registered is None:
            source_issues.append({"path": relative, "reason": "file_not_registered"})
        else:
            for key in ["bytes", "sha256"]:
                if actual[key] != registered.get(key):
                    source_issues.append({"path": relative, "field": key,
                                          "expected": registered.get(key), "actual": actual[key]})
        if path.suffix != ".csv":
            continue
        split = path.stem
        try:
            s, r, _ = audit_file(path, split, raw=raw)
            stats[split] = s
            records.extend(r)
            actual["rows"] = s["rows"]
            if registered and (registered.get("rows") != s["rows"] or registered.get("split") != split):
                source_issues.append({"path": relative, "reason": "registered_rows_or_split_mismatch"})
        except (ValueError, csv.Error) as exc:
            input_errors.append({"path": relative, "reason": str(exc)})

    reference_path = root / "docs" / "paper_reference.json"
    differences, internal_issues, reference_hash = [], [], None
    try:
        raw = reference_path.read_bytes()
        reference_hash = sha256(raw)
        reference = json.loads(raw.decode("utf-8"))
        validate_reference(reference)
        differences = compare_paper(stats, reference)
        internal_issues = paper_internal_checks(reference)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        reference_errors.append({"path": "docs/paper_reference.json", "reason": str(exc)})
    duplicates = duplicate_audit(records)
    by_ref = {(r["split"], r["source_index"], r["row_number"]): r["comment"] for r in records}
    for pairs in duplicates["pairs"].values():
        for pair in pairs:
            for side in ["left", "right"]:
                ref = pair[side]
                text = by_ref[(ref["split"], ref["source_index"], ref["row_number"])]
                pair[side + "_preview"] = " ".join(text.split())[:240]
    provenance = manifest.get("provenance", {})
    if not isinstance(provenance, dict):
        source_issues.append({"path": "data/source_manifest.json", "reason": "provenance_not_object"})
        provenance = {}
    unknowns = [key for key in ["upstream_url", "upstream_release_or_commit", "license_file", "collection_timestamp"]
                if not provenance.get(key)]
    if not provenance.get("official_version_verified"):
        unknowns.append("official_version_verified")
    script_dir = Path(__file__).resolve().parent
    report = {
        "audit_version": 2, "policy_version": "uit-visfd-local-v1",
        "registered_snapshot_id": manifest.get("local_snapshot_id"),
        "source_manifest_sha256": manifest_hash, "observed_files": observed,
        "implementation_sha256": {name: sha256((script_dir / name).read_bytes()) for name in
                                  ["audit_dataset.py", "audit_profile.py", "audit_quality.py", "audit_report.py"]},
        "paper_reference_sha256": reference_hash, "source_issues": source_issues,
        "input_errors": input_errors, "reference_errors": reference_errors,
        "provenance_unknowns": unknowns, "splits": stats, "duplicates": duplicates,
        "missing_train_labels": sorted(VALID_LABELS - set(stats.get("Train", {}).get("label_counts", {}))) if "Train" in stats else [],
        "paper_differences": differences, "paper_internal_issues": internal_issues,
    }
    report["checks"] = quality_checks(report)
    counts = Counter(c["status"] for c in report["checks"])
    report["summary"] = {
        "status": "FAIL" if counts["FAIL"] else "WARN" if counts["WARN"] else "PASS",
        "pass_checks": counts["PASS"], "warn_checks": counts["WARN"], "fail_checks": counts["FAIL"],
        "readable_splits": len(stats), "expected_splits": len(SPLITS),
        "rows_read": sum(s["rows"] for s in stats.values()),
    }
    report["report_id"] = "sha256:" + sha256(json.dumps(report, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return report


def main():
    import argparse
    from audit_report import dataset_doc, duplicate_doc

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fail-on-warn", action="store_true", help="Exit 2 khi có WARN và không có FAIL.")
    args = parser.parse_args()
    report = run_audit(ROOT)
    # Ghi cả kết quả FAIL: không để báo cáo thành công cũ giả làm kết quả hiện tại.
    write_json(ROOT / "reports" / "data_audit.json", report)
    write_text_atomic(ROOT / "docs" / "DATASET.md", dataset_doc(report))
    write_text_atomic(ROOT / "reports" / "duplicate_candidates.md", duplicate_doc(report))
    print("Audit:", report["summary"])
    print("Rows:", {split: s["rows"] for split, s in report["splits"].items()})
    print("Duplicate candidates:", report["duplicates"]["counts"])
    print("CSV/paper differences:", len(report["paper_differences"]))
    print("Paper arithmetic issues:", len(report["paper_internal_issues"]))
    print("Report: docs/DATASET.md; evidence: reports/duplicate_candidates.md")
    if report["summary"]["status"] == "FAIL":
        return 1
    return 2 if args.fail_on_warn and report["summary"]["status"] == "WARN" else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except OSError as exc:
        print(f"Không thể đọc/ghi báo cáo audit: {exc}", file=sys.stderr)
        sys.exit(1)
