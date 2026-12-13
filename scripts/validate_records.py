"""Chính sách validation v1: lỗi nguồn chặn; lỗi record được quarantine có chủ đích."""
import csv
import io
from collections import Counter, defaultdict

from audit_dataset import COLUMNS, SPLITS, parse_labels, sha256

POLICY_VERSION = "record-validation-v1"
RECORD_REASONS = {
    "csv_field_count", "invalid_rating", "invalid_label_syntax", "unknown_label", "repeated_aspect",
    "missing_or_blank_comment", "missing_or_blank_n_star", "missing_or_blank_date_time", "missing_or_blank_label",
}
RECORD_RULES = {f"{split}.{rule}" for split in SPLITS
                for rule in ["required_fields", "csv_field_count", "rating", "labels"]}


def enforce_policy(audit, quarantine_invalid=False, fail_on_warn=False):
    failed = [c for c in audit["checks"] if c["status"] == "FAIL"]
    if failed and not quarantine_invalid:
        raise ValueError("Audit có FAIL; không nạp dữ liệu. Chạy audit CLI để xem chi tiết.")
    if quarantine_invalid:
        fatal_rules = [c["rule"] for c in failed if c["rule"] not in RECORD_RULES]
        unknown_errors = sorted({e["reason"] for s in audit["splits"].values() for e in s["errors"]
                                 if e["reason"] not in RECORD_REASONS})
        if fatal_rules or unknown_errors:
            raise ValueError(f"Lỗi nguồn/file/định danh không được quarantine: {fatal_rules}; {unknown_errors}")
    if fail_on_warn and any(c["status"] == "WARN" for c in audit["checks"]):
        raise ValueError("Audit còn WARN và đã bật --fail-on-warn; không nạp dữ liệu.")


def partition_records(captured, audit):
    """Dùng cùng bytes đã đối chiếu audit; bảo toàn record lỗi và tham chiếu nguồn."""
    accepted = {s: [] for s in SPLITS}
    rejected, accounting = [], {}
    for split in SPLITS:
        relative = f"data/{split}.csv"
        raw = captured[relative]
        source_hash = sha256(raw)
        text = raw.decode("utf-8-sig")
        # StringIO newline='' nhận đúng CR/LF/CRLF; không dùng str.splitlines vì
        # nó còn tách cả một số ký tự Unicode không phải ranh giới dòng CSV.
        physical_lines = list(io.StringIO(text, newline=""))
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        if next(reader, None) != COLUMNS:
            raise ValueError(f"{relative}: schema thay đổi sau audit.")
        row_errors = defaultdict(list)
        for error in audit["splits"][split]["errors"]:
            if error["reason"] not in RECORD_REASONS:
                raise ValueError("Lỗi không thuộc chính sách record: " + error["reason"])
            row_errors[error["row_number"]].append(error["reason"])
        record_number, rejected_count = 0, 0
        reason_counts = Counter()
        expected_labels = 0
        while True:
            start_line = reader.line_num
            try:
                fields = next(reader)
            except StopIteration:
                break
            if not fields:
                # DictReader dùng trong audit cũng bỏ dòng vật lý hoàn toàn trống.
                continue
            record_number += 1
            reasons = sorted(set(row_errors.get(record_number, [])))
            if reasons:
                rejected_count += 1
                reason_counts.update(reasons)
                rejected.append({
                    "source_snapshot_id": audit["registered_snapshot_id"],
                    "source_file": relative, "source_file_sha256": source_hash,
                    "split": split, "source_index": fields[0] if fields else None,
                    "source_record_number": record_number,
                    "csv_line_start": start_line + 1, "csv_line_end": reader.line_num,
                    "reason_codes": reasons, "raw_fields": fields,
                    "raw_csv_record": "".join(physical_lines[start_line:reader.line_num]),
                })
            else:
                if len(fields) != len(COLUMNS):
                    raise ValueError("Audit không ghi nhận lỗi số trường; dừng để tránh bỏ sót.")
                row = dict(zip(COLUMNS, fields))
                accepted[split].append((record_number, row))
                expected_labels += len(parse_labels(row["label"]))
        source_count = audit["splits"][split]["rows"]
        if record_number != source_count or len(accepted[split]) + rejected_count != source_count:
            raise ValueError(f"Không đối soát được accepted + quarantined = source cho {split}.")
        if set(row_errors) - set(range(1, record_number + 1)):
            raise ValueError("Tham chiếu lỗi audit không khớp record nguồn.")
        accounting[split] = {
            "source_records": source_count, "accepted_records": len(accepted[split]),
            "quarantined_records": rejected_count, "accepted_label_rows": expected_labels,
            "reconciled": True, "reason_counts": dict(reason_counts),
        }
    return accepted, rejected, accounting
