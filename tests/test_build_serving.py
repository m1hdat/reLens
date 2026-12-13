"""Serving contracts, leakage boundaries và các trường hợp artifact không hợp lệ."""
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
from build_serving import label_schema, make_views, read_jsonl, run_serving
from ingest_dataset import build_tables, json_bytes, run_ingestion
from test_audit_dataset import PROJECT, fixture_project
from test_ingest_dataset import captured_fixture
from test_validate_records import dirty_project


class ServingTests(unittest.TestCase):
    def test_targets_distinguish_absence_neutral_and_others_without_leaking_features(self):
        captured, _ = captured_fixture()
        captured["data/Train.csv"] = captured["data/Train.csv"].replace(b"BATTERY#Positive", b"BATTERY#Neutral")
        reviews, labels = build_tables(captured, "snapshot-a")
        files, _ = make_views(reviews, labels)
        feature = read_jsonl(files["model/Train/features.jsonl"], "features")[0]
        target = read_jsonl(files["model/Train/targets.jsonl"], "targets")[0]
        self.assertEqual(set(feature), {"review_id", "comment"})
        self.assertEqual(feature["comment"], reviews[0]["comment"])
        self.assertEqual(target["aspect_presence"]["BATTERY"], 1)
        self.assertEqual(target["sentiments"]["BATTERY"], "Neutral")
        self.assertEqual(target["sentiment_mask"]["BATTERY"], 1)
        self.assertEqual(target["aspect_presence"]["CAMERA"], 0)
        self.assertIsNone(target["sentiments"]["CAMERA"])
        self.assertEqual(target["sentiment_mask"]["CAMERA"], 0)
        self.assertEqual(target["aspect_presence"]["OTHERS"], 1)
        self.assertNotIn("OTHERS", target["sentiments"])
        self.assertNotIn("OTHERS", target["sentiment_mask"])
        self.assertEqual(len(target["aspect_presence"]), 11)
        self.assertEqual(len(target["sentiments"]), 10)

    def test_test_labels_and_vocabulary_do_not_change_train_or_schema(self):
        captured, _ = captured_fixture()
        reviews, labels = build_tables(captured, "snapshot-a")
        before, _ = make_views(reviews, labels)
        changed_reviews, changed_labels = deepcopy(reviews), deepcopy(labels)
        test_id = next(r["review_id"] for r in changed_reviews if r["split"] == "Test")
        for r in changed_reviews:
            if r["split"] == "Test":
                r["comment"] = "TEST_ONLY_VOCABULARY_SENTINEL"
        for l in changed_labels:
            if l["review_id"] == test_id and l["aspect"] == "BATTERY":
                l["aspect"], l["sentiment"] = "CAMERA", "Negative"
        after, _ = make_views(changed_reviews, changed_labels)
        for split in ["Train", "Dev"]:
            for name in ["features", "targets"]:
                key = f"model/{split}/{name}.jsonl"
                self.assertEqual(before[key], after[key])
        self.assertEqual(before["label_schema.json"], after["label_schema.json"])
        self.assertNotEqual(before["model/Test/targets.jsonl"], after["model/Test/targets.jsonl"])

    def test_dashboard_counts_and_evidence_are_annotation_not_prediction(self):
        captured, _ = captured_fixture()
        reviews, labels = build_tables(captured, "snapshot-a")
        files, stats = make_views(reviews, labels)
        counts = read_jsonl(files["dashboard/aspect_sentiment_counts.jsonl"], "counts")
        evidence = read_jsonl(files["dashboard/evidence.jsonl"], "evidence")
        self.assertEqual(len(counts), 44)
        self.assertEqual(len(evidence), 6)
        all_rows = {r["aspect"]: r for r in counts if r["split"] == "All"}
        self.assertEqual(all_rows["BATTERY"]["review_count"], 3)
        self.assertEqual(all_rows["BATTERY"]["sentiment_counts"]["Positive"], 3)
        self.assertEqual(all_rows["CAMERA"]["review_count"], 0)
        self.assertIsNone(all_rows["OTHERS"]["sentiment_counts"])
        ids = {r["review_id"] for r in reviews}
        self.assertTrue(all(e["review_id"] in ids and e["label_origin"] == "dataset_annotation" for e in evidence))
        self.assertEqual(stats["dashboard_aggregate_rows"], 44)

    def test_jsonl_does_not_split_valid_unicode_line_separators_inside_comment(self):
        value = {"comment": "Âm thanh\u0085vẫn ổn\u2028ĐÃ MUA\n👌", "review_id": "example"}
        self.assertEqual(read_jsonl(json_bytes(value), "example"), [value])

    def test_repeat_is_stable_and_keeps_ingestion_bundle_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            ingestion = run_ingestion(root)
            source = root / ingestion["output_directory"]
            source_before = {p.name: p.read_bytes() for p in source.iterdir()}
            first = run_serving(root)
            folder = root / first["output_directory"]
            before = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
            second = run_serving(root)
            self.assertEqual(first["action"], "CREATED")
            self.assertEqual(second["action"], "REUSED")
            self.assertEqual(first["serving_id"], second["serving_id"])
            self.assertEqual(before, {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()})
            self.assertEqual(source_before, {p.name: p.read_bytes() for p in source.iterdir()})

    def test_modified_ingestion_or_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            ingestion = run_ingestion(root)
            path = root / ingestion["output_directory"] / "reviews.jsonl"
            before = path.read_bytes()
            path.write_bytes(before + b"\n")
            with self.assertRaisesRegex(ValueError, "không toàn vẹn"):
                run_serving(root)
            self.assertFalse((root / "data" / "serving").exists())
            path.write_bytes(before)
            source = root / "data" / "Test.csv"
            source.write_bytes(source.read_bytes() + b"\r\n")
            with self.assertRaisesRegex(ValueError, "Nguồn hiện tại khác"):
                run_serving(root)

    def test_partial_build_rejected_even_when_explicitly_pinned(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            partial = run_ingestion(root, quarantine_invalid=True)
            with self.assertRaises(ValueError):
                run_serving(root)
            with self.assertRaisesRegex(ValueError, "build đầy đủ"):
                run_serving(root, partial["build_id"])
            self.assertFalse((root / "data" / "serving").exists())

    def test_failed_latest_does_not_silently_fall_back_but_explicit_pin_works(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            original = run_ingestion(root)
            (root / "reports" / "ingestion_latest.json").write_bytes(json_bytes({"status": "FAILED", "published": False}))
            with self.assertRaisesRegex(ValueError, "không SUCCESS"):
                run_serving(root)
            pinned = run_serving(root, original["build_id"])
            self.assertEqual(pinned["status"], "SUCCESS")

    def test_serving_tampering_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            run_ingestion(root)
            created = run_serving(root)
            path = root / created["output_directory"] / "model" / "Train" / "features.jsonl"
            path.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "không tự ghi đè"):
                run_serving(root)
            self.assertEqual(path.read_bytes(), b"tampered")
            latest = json.loads((root / "reports" / "serving_latest.json").read_text(encoding="utf-8"))
            self.assertEqual(latest["status"], "FAILED")

    def test_write_failure_does_not_publish_partial_serving(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            run_ingestion(root)
            original = Path.write_bytes

            def fail_evidence(path, raw):
                if path.name == "evidence.jsonl" and any(p.startswith(".staging-") for p in path.parts):
                    raise OSError("simulated serving write failure")
                return original(path, raw)

            with patch.object(Path, "write_bytes", fail_evidence):
                with self.assertRaisesRegex(ValueError, "simulated"):
                    run_serving(root)
            self.assertEqual(list((root / "data" / "serving" / "v1").iterdir()), [])

    def test_cli_from_another_directory_creates_then_reuses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            run_ingestion(root)
            for name in ["build_serving.py", "ingest_dataset.py", "validate_records.py"]:
                shutil.copyfile(PROJECT / "scripts" / name, root / "scripts" / name)
            command = [sys.executable, "-X", "utf8", str(root / "scripts" / "build_serving.py")]
            first = subprocess.run(command, cwd=root / "docs", capture_output=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn(b"CREATED", first.stdout)
            second = subprocess.run(command, cwd=root / "docs", capture_output=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn(b"REUSED", second.stdout)


if __name__ == "__main__":
    unittest.main()
