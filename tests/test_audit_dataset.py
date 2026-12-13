"""Kiểm tra hợp đồng dữ liệu và các trường hợp dễ làm sai kết quả audit."""
import csv
import json
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_dataset import (COLUMNS, audit_file, check_manifest, date_kind,
                           duplicate_audit, parse_labels, run_audit, sha256)
from audit_profile import distribution, profile_labels, profile_text
from audit_quality import paper_internal_checks
from audit_report import dataset_doc, duplicate_doc

PROJECT = Path(__file__).resolve().parents[1]


def fixture_project(root, empty_train=False):
    """Dataset giả nhỏ, tách hoàn toàn khỏi nguồn thật; đủ để chạy CLI thật."""
    (root / "data").mkdir()
    (root / "docs").mkdir()
    (root / "scripts").mkdir()
    files = []
    for split in ["Train", "Dev", "Test"]:
        path = root / "data" / f"{split}.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(COLUMNS)
            if not (split == "Train" and empty_train):
                writer.writerow([0, f"Review {split}: pin tốt, màn hình rõ", 5,
                                 "2 tuần trước", "{BATTERY#Positive};{OTHERS};"])
        _, _, meta = audit_file(path, split)
        files.append(meta)
    paper = root / "data" / "data-paper.pdf"
    paper.write_bytes(b"fixture bytes only; no PDF parsing in this test")
    files.append({"path": "data/data-paper.pdf", "bytes": paper.stat().st_size,
                  "sha256": sha256(paper.read_bytes())})
    check_manifest(root / "data" / "source_manifest.json", files)
    shutil.copyfile(PROJECT / "docs" / "paper_reference.json", root / "docs" / "paper_reference.json")
    for name in ["audit_dataset.py", "audit_profile.py", "audit_quality.py", "audit_report.py"]:
        shutil.copyfile(PROJECT / "scripts" / name, root / "scripts" / name)


class AuditTests(unittest.TestCase):
    def test_multiline_csv_preserves_text_and_rejects_bad_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Train.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(COLUMNS)
                writer.writerow([0, 'Pin đẹp, "ổn"\nKhông nóng 👌', 5,
                                 "2 tuần trước", "{GENERAL#Positive};{OTHERS};"])
                writer.writerow([1, "   ", 6, "31/2/2020", "{HEAT#Positive};"])
            before = path.read_bytes()
            stats, rows, _ = audit_file(path, "Train")
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["comment"], 'Pin đẹp, "ổn"\nKhông nóng 👌')
            self.assertEqual(stats["date_counts"]["relative_unresolved"], 1)
            reasons = {item["reason"] for item in stats["errors"]}
            self.assertTrue({"missing_or_blank_comment", "invalid_rating", "unknown_label"} <= reasons)
            self.assertEqual(stats["warnings"][0]["reason"], "date_invalid_calendar_date")
            self.assertEqual(path.read_bytes(), before)

    def test_labels_do_not_invent_sentiment_for_others(self):
        self.assertEqual(parse_labels("{GENERAL#Positive};{OTHERS};"),
                         ["GENERAL#Positive", "OTHERS"])
        for value in ["{OTHERS#Neutral};", "{BATTERY#Positive};{BATTERY#Negative};",
                      "{GENERAL#Positive}", "", "{HEAT#Negative};"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_labels(value)

    def test_schema_mismatch_stops_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Train.csv"
            path.write_text("index,text,label\n0,ok,{OTHERS};\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                audit_file(path, "Train")

    def test_manifest_detects_changed_source_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source_manifest.json"
            files = [{"path": "data/Train.csv", "sha256": "old", "rows": 1}]
            first = check_manifest(path, files)
            before = path.read_bytes()
            self.assertEqual(check_manifest(path, files), first)
            with self.assertRaises(ValueError):
                check_manifest(path, [{**files[0], "sha256": "changed"}])
            self.assertEqual(path.read_bytes(), before)

    def test_duplicate_filter_agrees_with_exhaustive_comparison(self):
        # So sánh thuật toán lọc ứng viên với cách xét mọi cặp trên dữ liệu giả.
        rng = random.Random(12)
        texts = ["MÁY tốt", "máy   tốt", "máy   tốt"]
        for _ in range(50):
            tokens = rng.sample([f"word{i}" for i in range(35)], rng.randint(5, 25))
            texts.extend([" ".join(tokens), " ".join(tokens + ["extra"])])
        records = [{"split": "Train" if i % 2 else "Dev", "row_number": i + 1,
                    "source_index": str(i), "comment": text}
                   for i, text in enumerate(texts)]
        result = duplicate_audit(records)
        self.assertEqual(result["counts"]["exact"]["pairs"], 1)
        self.assertEqual(result["counts"]["normalized_only"]["pairs"], 2)
        actual = {(p["left"]["row_number"], p["right"]["row_number"])
                  for p in result["pairs"]["token_jaccard_only"]}
        expected = set()
        for i in range(3, len(texts)):
            for j in range(3, i):
                a, b = set(texts[i].split()), set(texts[j].split())
                if texts[i] != texts[j] and 10 * len(a & b) >= 9 * len(a | b):
                    expected.add((j + 1, i + 1))
        self.assertEqual(actual, expected)

    def test_dates_do_not_fabricate_absolute_time(self):
        self.assertEqual(date_kind("2 tuần trước"), "relative_unresolved")
        self.assertEqual(date_kind("29/2/2020"), "absolute_day_month_year")
        self.assertEqual(date_kind("29/2/2019"), "invalid_calendar_date")
        self.assertEqual(date_kind("yesterday"), "unrecognized")

    def test_statistics_have_explicit_denominator_and_percentiles(self):
        self.assertEqual(distribution([0, 10])["p50"], 5)
        self.assertEqual(distribution([0, 10])["p95"], 9.5)
        self.assertIsNone(distribution([])["mean"])
        profile = profile_labels([["BATTERY#Positive", "OTHERS"]],
                                 ["BATTERY", "GENERAL"], ["Positive", "Neutral", "Negative"], 2)
        self.assertEqual(profile["invalid_label_rows"], 1)
        self.assertEqual(profile["aspect_support"]["BATTERY"]["absent_in_valid_label_rows"], 0)
        self.assertEqual(profile["aspect_support"]["GENERAL"]["absent_in_valid_label_rows"], 1)
        self.assertEqual(profile["others_with_other_labels_rows"], 1)

    def test_paper_internal_arithmetic_is_independent_of_csv(self):
        reference = json.loads((PROJECT / "docs" / "paper_reference.json").read_text(encoding="utf-8"))
        issues = paper_internal_checks(reference)
        self.assertEqual({i["field"] for i in issues},
                         {"Table3/Train/Neutral/total", "Table3/PRICE/total", "Table3/STORAGE/total"})

    def test_report_is_deterministic_and_does_not_modify_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            before = {p.name: p.read_bytes() for p in (root / "data").iterdir()}
            first, second = run_audit(root), run_audit(root)
            self.assertEqual(first, second)
            self.assertEqual(first["summary"]["fail_checks"], 0)
            self.assertEqual(first["summary"]["status"], "WARN")
            self.assertEqual({p.name: p.read_bytes() for p in (root / "data").iterdir()}, before)
            self.assertIn(first["report_id"], dataset_doc(first))
            self.assertIn(first["report_id"], duplicate_doc(first))

    def test_header_only_dataset_is_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root, empty_train=True)
            report = run_audit(root)
            self.assertEqual(report["summary"]["status"], "FAIL")
            self.assertTrue(any(c["rule"] == "Train.nonempty" and c["status"] == "FAIL" for c in report["checks"]))

    def test_bad_manifest_and_missing_source_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            (root / "data" / "source_manifest.json").write_text("null", encoding="utf-8")
            (root / "data" / "Test.csv").unlink()
            report = run_audit(root)
            self.assertEqual(report["summary"]["status"], "FAIL")
            self.assertEqual(report["summary"]["readable_splits"], 2)
            self.assertTrue(report["source_issues"])
            self.assertTrue(report["input_errors"])

    def test_cli_failure_replaces_previous_success_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            command = [sys.executable, "-X", "utf8", str(root / "scripts" / "audit_dataset.py")]
            manifest_before = (root / "data" / "source_manifest.json").read_bytes()
            normal = subprocess.run(command, cwd=root / "docs", capture_output=True)
            self.assertEqual(normal.returncode, 0, normal.stderr)
            output = root / "reports" / "data_audit.json"
            old = json.loads(output.read_text(encoding="utf-8"))
            strict = subprocess.run(command + ["--fail-on-warn"], capture_output=True)
            self.assertEqual(strict.returncode, 2, strict.stderr)
            (root / "data" / "Dev.csv").write_bytes(b"\xffinvalid UTF-8")
            failed = subprocess.run(command, capture_output=True)
            self.assertEqual(failed.returncode, 1, failed.stderr)
            new = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(new["summary"]["status"], "FAIL")
            self.assertNotEqual(old["report_id"], new["report_id"])
            self.assertIn("Kết quả tổng: FAIL", (root / "docs" / "DATASET.md").read_text(encoding="utf-8"))
            self.assertEqual((root / "data" / "source_manifest.json").read_bytes(), manifest_before)

    def test_extra_csv_fields_are_fail_and_schema_failure_is_structured(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            path = root / "data" / "Train.csv"
            with path.open("a", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerow([1, "pin ổn", 4, "1/1/2020", "{BATTERY#Positive};", "extra"])
            report = run_audit(root)
            self.assertTrue(any(c["rule"] == "Train.csv_field_count" and c["status"] == "FAIL" for c in report["checks"]))
            path.write_text("bad,header\nx,y\n", encoding="utf-8")
            report = run_audit(root)
            self.assertEqual(report["summary"]["status"], "FAIL")
            self.assertTrue(report["input_errors"])

    def test_missing_paper_reference_is_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            (root / "docs" / "paper_reference.json").unlink()
            report = run_audit(root)
            self.assertEqual(report["summary"]["status"], "FAIL")
            self.assertTrue(report["reference_errors"])

    def test_encoding_signal_does_not_flag_valid_uppercase_vietnamese(self):
        profile = profile_text(["Âm thanh tốt, ĐÃ MUA", "MÃ¡y ok, k chÃª Ä‘iá»ƒm nÃ o", "Máy tốt 👌"])
        self.assertEqual(profile["flag_counts"]["possible_mojibake"], 1)
        self.assertEqual(profile["first_10_row_numbers_per_flag"]["possible_mojibake"], [2])

    def test_incomplete_reference_is_fail_instead_of_silent_partial_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            path = root / "docs" / "paper_reference.json"
            reference = json.loads(path.read_text(encoding="utf-8"))
            reference["table3"]["Train"]["STORAGE"] = [59, 107]
            path.write_text(json.dumps(reference), encoding="utf-8")
            report = run_audit(root)
            self.assertEqual(report["summary"]["status"], "FAIL")
            self.assertTrue(report["reference_errors"])


if __name__ == "__main__":
    unittest.main()
