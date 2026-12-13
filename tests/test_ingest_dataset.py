"""Kiểm tra ingestion bằng nguồn giả; không sửa CSV thật."""
import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_dataset import COLUMNS, SPLITS, run_audit
from ingest_dataset import (SCHEMA_VERSION, IngestionError, build_tables, jsonl_bytes, make_review_id,
                            run_ingestion, validate_tables)
from test_audit_dataset import PROJECT, fixture_project


def captured_fixture():
    sources = {}
    # Dùng cùng nội dung ở cả ba split để chứng minh không gộp theo nội dung.
    text = 'Pin tốt, "ổn" 👌\nKhông chê camera\r\nDòng cuối'
    for split in SPLITS:
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        writer.writerow([0, text, 5, "2 tuần trước", "{BATTERY#Positive};{OTHERS};"])
        sources[f"data/{split}.csv"] = stream.getvalue().encode("utf-8")
    return sources, text


class IngestionTests(unittest.TestCase):
    def test_ids_identify_source_not_content(self):
        self.assertEqual(make_review_id("snapshot-a", "Train", "0"), make_review_id("snapshot-a", "Train", "0"))
        self.assertNotEqual(make_review_id("snapshot-a", "Train", "0"), make_review_id("snapshot-a", "Test", "0"))
        self.assertNotEqual(make_review_id("snapshot-a", "Train", "0"), make_review_id("snapshot-b", "Train", "0"))

    def test_roundtrip_preserves_unicode_newlines_and_null(self):
        captured, original_text = captured_fixture()
        reviews, labels = build_tables(captured, "snapshot-a")
        self.assertEqual(len(reviews), 3)
        self.assertEqual(len({r["review_id"] for r in reviews}), 3)
        self.assertEqual(len({r["content_sha256"] for r in reviews}), 1)
        restored = [json.loads(line) for line in jsonl_bytes(reviews).splitlines()]
        self.assertEqual(len(restored), 3)
        for r in restored:
            self.assertEqual(r["comment"], original_text)
            self.assertEqual(r["date_time_raw"], "2 tuần trước")
            self.assertIsInstance(r["n_star"], int)
        for label in labels:
            if label["aspect"] == "OTHERS":
                self.assertIsNone(label["sentiment"])

    def test_repeat_reuses_complete_bundle_and_preserves_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            before = {p.name: p.read_bytes() for p in (root / "data").iterdir()}
            first = run_ingestion(root)
            bundle = root / first["output_directory"]
            output_before = {p.name: p.read_bytes() for p in bundle.iterdir()}
            second = run_ingestion(root)
            self.assertEqual(first["action"], "CREATED")
            self.assertEqual(second["action"], "REUSED")
            self.assertEqual(first["build_id"], second["build_id"])
            self.assertEqual({p.name: p.read_bytes() for p in bundle.iterdir()}, output_before)
            self.assertEqual({p.name: p.read_bytes() for p in (root / "data").iterdir() if p.is_file()}, before)
            self.assertEqual(second["integrity"]["unique_review_ids"], 3)
            self.assertEqual(second["integrity"]["orphan_labels"], 0)

    def test_fail_audit_blocks_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            path = root / "data" / "Train.csv"
            path.write_bytes(path.read_bytes().replace(b"BATTERY#Positive", b"HEAT#Negative"))
            with self.assertRaises(IngestionError):
                run_ingestion(root)
            self.assertFalse((root / "data" / "ingested").exists())
            latest = json.loads((root / "reports" / "ingestion_latest.json").read_text(encoding="utf-8"))
            self.assertEqual(latest["status"], "FAILED")
            self.assertEqual(latest["audit_summary"]["status"], "FAIL")

    def test_source_changed_after_audit_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)

            def change_after_audit(project):
                audit = run_audit(project)
                path = project / "data" / "Dev.csv"
                path.write_bytes(path.read_bytes() + b"\r\n")
                return audit

            with patch("ingest_dataset.run_audit", side_effect=change_after_audit):
                with self.assertRaisesRegex(IngestionError, "đã thay đổi sau audit"):
                    run_ingestion(root)
            self.assertFalse((root / "data" / "ingested").exists())

    def test_tampered_bundle_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            first = run_ingestion(root)
            labels_path = root / first["output_directory"] / "review_labels.jsonl"
            labels_path.write_bytes(b"tampered")
            with self.assertRaisesRegex(IngestionError, "không toàn vẹn"):
                run_ingestion(root)
            self.assertEqual(labels_path.read_bytes(), b"tampered")
            latest = json.loads((root / "reports" / "ingestion_latest.json").read_text(encoding="utf-8"))
            self.assertEqual(latest["status"], "FAILED")

    def test_referential_integrity_and_duplicate_keys_are_enforced(self):
        sources, _ = captured_fixture()
        reviews, labels = build_tables(sources, "snapshot-a")
        audit = {"splits": {s: {"rows": 1, "labels_including_others": 2} for s in SPLITS}}
        self.assertEqual(validate_tables(reviews, labels, audit)["label_roundtrip_matches"], 3)
        orphan = deepcopy(labels)
        orphan[0]["review_id"] = "missing"
        with self.assertRaisesRegex(IngestionError, "orphan label"):
            validate_tables(reviews, orphan, audit)
        duplicate = deepcopy(labels)
        duplicate[1] = deepcopy(duplicate[0])
        with self.assertRaisesRegex(IngestionError, "Trùng khóa"):
            validate_tables(reviews, duplicate, audit)
        invalid_null = deepcopy(labels)
        invalid_null[1]["sentiment"] = "Neutral"
        with self.assertRaisesRegex(IngestionError, "null"):
            validate_tables(reviews, invalid_null, audit)

    def test_write_failure_does_not_publish_partial_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            original_write = Path.write_bytes

            def fail_second_table(path, data):
                if path.name == "review_labels.jsonl" and any(p.startswith(".staging-") for p in path.parts):
                    raise OSError("simulated write failure")
                return original_write(path, data)

            with patch.object(Path, "write_bytes", fail_second_table):
                with self.assertRaisesRegex(IngestionError, "simulated write failure"):
                    run_ingestion(root)
            self.assertEqual(list((root / "data" / "ingested" / f"v{SCHEMA_VERSION}").iterdir()), [])

    def test_cli_strict_blocks_warn_then_default_creates_and_reuses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            shutil.copyfile(PROJECT / "scripts" / "ingest_dataset.py", root / "scripts" / "ingest_dataset.py")
            shutil.copyfile(PROJECT / "scripts" / "validate_records.py", root / "scripts" / "validate_records.py")
            command = [sys.executable, "-X", "utf8", str(root / "scripts" / "ingest_dataset.py")]
            strict = subprocess.run(command + ["--fail-on-warn"], cwd=root / "docs", capture_output=True)
            self.assertEqual(strict.returncode, 1, strict.stderr)
            self.assertFalse((root / "data" / "ingested").exists())
            first = subprocess.run(command, cwd=root / "docs", capture_output=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn(b"CREATED", first.stdout)
            second = subprocess.run(command, cwd=root / "docs", capture_output=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn(b"REUSED", second.stdout)


if __name__ == "__main__":
    unittest.main()
