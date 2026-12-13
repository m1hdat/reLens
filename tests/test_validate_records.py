"""Dữ liệu lỗi ở đây đều là fixture tổng hợp; không sửa CSV benchmark."""
import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_dataset import SPLITS, sha256
from ingest_dataset import IngestionError, make_review_id, run_ingestion
from test_audit_dataset import PROJECT, fixture_project


def register_synthetic_sources(root):
    """Đăng ký nguồn giả đã tạo cho test; không phải lệnh sửa manifest dữ liệu thật."""
    path = root / "data" / "source_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    files = []
    for split in SPLITS:
        source = root / "data" / f"{split}.csv"
        raw = source.read_bytes()
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True))
        files.append({"path": f"data/{split}.csv", "split": split,
                      "bytes": len(raw), "sha256": sha256(raw), "rows": len(rows)})
    raw = (root / "data" / "data-paper.pdf").read_bytes()
    files.append({"path": "data/data-paper.pdf", "bytes": len(raw), "sha256": sha256(raw)})
    manifest["files"] = files
    manifest["local_snapshot_id"] = "sha256:" + sha256(json.dumps(files, sort_keys=True).encode("utf-8"))
    manifest["provenance"]["synthetic_test_fixture"] = True
    path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def dirty_project(root):
    fixture_project(root)
    path = root / "data" / "Train.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["index", "comment", "n_star", "date_time", "label"])
        writer.writerow([0, "Máy ổn", 5, "1/1/2020", "{GENERAL#Positive};"])
        writer.writerow([1, 'Camera "đẹp"\nnhưng nóng', 4, "1/1/2020", "{HEAT#Negative};"])
        writer.writerow([2, "Pin tốt", 6, "1/1/2020", "{BATTERY#Positive};"])
        writer.writerow([3, "   ", 4, "1/1/2020", "{GENERAL#Positive};"])
        writer.writerow([4, "Thừa trường", 4, "1/1/2020", "{GENERAL#Positive};", "giữ nguyên trường thừa"])
        writer.writerow([5, "Thiếu nhãn", 4, "1/1/2020"])
        writer.writerow([6, "Pin trái chiều", 3, "1/1/2020", "{BATTERY#Positive};{BATTERY#Negative};"])
        stream.write("\r\n")
        writer.writerow([7, "Pin không tốt 👌\r\nMáy còn ổn", 2, "2 tuần trước", "{BATTERY#Negative};{OTHERS};"])
    register_synthetic_sources(root)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class ValidationTests(unittest.TestCase):
    def test_default_blocks_even_registered_record_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            with self.assertRaisesRegex(IngestionError, "Audit có FAIL"):
                run_ingestion(root)
            self.assertFalse((root / "data" / "ingested").exists())

    def test_partition_accounts_for_every_record_and_keeps_whole_review_out(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            source_before = {p.name: p.read_bytes() for p in (root / "data").iterdir()}
            result = run_ingestion(root, quarantine_invalid=True)
            folder = root / result["output_directory"]
            reviews = read_jsonl(folder / "reviews.jsonl")
            labels = read_jsonl(folder / "review_labels.jsonl")
            rejected = read_jsonl(folder / "quarantine.jsonl")
            validation = read_json(folder / "validation.json")
            self.assertEqual(result["status"], "SUCCESS_WITH_QUARANTINE")
            self.assertEqual(result["audit_summary"]["status"], "FAIL")
            self.assertEqual(validation["benchmark_comparability"], "not_same_protocol")
            self.assertEqual(len(reviews), 4)
            self.assertEqual(len(labels), 7)
            self.assertEqual(len(rejected), 6)
            for split, counts in validation["source_accounting"].items():
                self.assertEqual(counts["source_records"], counts["accepted_records"] + counts["quarantined_records"])
            train = [r for r in reviews if r["split"] == "Train"]
            self.assertEqual([r["source_index"] for r in train], ["0", "7"])
            self.assertEqual(train[1]["source_record_number"], 8)
            ids = {r["review_id"] for r in reviews}
            self.assertTrue(all(label["review_id"] in ids for label in labels))
            for r in rejected:
                rejected_id = make_review_id(r["source_snapshot_id"], r["split"], r["source_index"])
                self.assertNotIn(rejected_id, ids)
            self.assertEqual({p.name: p.read_bytes() for p in (root / "data").iterdir() if p.is_file()}, source_before)

    def test_raw_record_multiline_extra_missing_and_multiple_reasons_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            result = run_ingestion(root, quarantine_invalid=True)
            rejected = read_jsonl(root / result["output_directory"] / "quarantine.jsonl")
            by_index = {r["source_index"]: r for r in rejected}
            self.assertEqual(by_index["4"]["raw_fields"][-1], "giữ nguyên trường thừa")
            self.assertEqual(len(by_index["5"]["raw_fields"]), 4)
            self.assertTrue({"csv_field_count", "missing_or_blank_label", "invalid_label_syntax"} <= set(by_index["5"]["reason_codes"]))
            self.assertIn('Camera "đẹp"\nnhưng nóng', by_index["1"]["raw_fields"])
            self.assertGreater(by_index["1"]["csv_line_end"], by_index["1"]["csv_line_start"])
            with (root / "data" / "Train.csv").open(encoding="utf-8", newline="") as stream:
                physical_lines = list(stream)
            for row in rejected:
                expected = "".join(physical_lines[row["csv_line_start"] - 1:row["csv_line_end"]])
                self.assertEqual(row["raw_csv_record"], expected)
                parsed = list(csv.reader(io.StringIO(row["raw_csv_record"], newline=""), strict=True))
                self.assertEqual(parsed, [row["raw_fields"]])

    def test_quarantine_mode_never_bypasses_source_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            source = root / "data" / "Dev.csv"
            source.write_bytes(source.read_bytes() + b"\r\n")
            with self.assertRaisesRegex(IngestionError, "nguồn/file/định danh"):
                run_ingestion(root, quarantine_invalid=True)
            self.assertFalse((root / "data" / "ingested").exists())

    def test_index_collision_blocks_whole_source_even_if_registered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            source = root / "data" / "Train.csv"
            raw = source.read_bytes().replace(b'1,"Camera', b'0,"Camera')
            source.write_bytes(raw)
            register_synthetic_sources(root)
            with self.assertRaisesRegex(IngestionError, "source_index"):
                run_ingestion(root, quarantine_invalid=True)

    def test_all_rows_in_one_split_can_be_quarantined_and_explicitly_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            source = root / "data" / "Train.csv"
            raw = source.read_bytes().replace(b"BATTERY#Positive", b"HEAT#Negative")
            source.write_bytes(raw)
            register_synthetic_sources(root)
            result = run_ingestion(root, quarantine_invalid=True)
            self.assertEqual(result["integrity"]["reviews_per_split"]["Train"], 0)
            self.assertEqual(result["integrity"]["labels_per_split"]["Train"], 0)
            self.assertEqual(result["integrity"]["quarantined_records"], 1)
            self.assertEqual(result["validation"]["dataset_role"], "partial_derived_snapshot")

    def test_repeat_quarantine_is_idempotent_and_mode_is_part_of_recipe(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            first = run_ingestion(root, quarantine_invalid=True)
            folder = root / first["output_directory"]
            before = {p.name: p.read_bytes() for p in folder.iterdir()}
            second = run_ingestion(root, quarantine_invalid=True)
            self.assertEqual(second["action"], "REUSED")
            self.assertEqual(first["build_id"], second["build_id"])
            self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir()})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            strict = run_ingestion(root)
            opt_in = run_ingestion(root, quarantine_invalid=True)
            self.assertNotEqual(strict["build_id"], opt_in["build_id"])
            self.assertEqual(opt_in["integrity"]["quarantined_records"], 0)

    def test_partial_cli_has_exit_two_and_strict_warn_still_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            for name in ["ingest_dataset.py", "validate_records.py"]:
                shutil.copyfile(PROJECT / "scripts" / name, root / "scripts" / name)
            command = [sys.executable, "-X", "utf8", str(root / "scripts" / "ingest_dataset.py"), "--quarantine-invalid"]
            blocked = subprocess.run(command + ["--fail-on-warn"], capture_output=True)
            self.assertEqual(blocked.returncode, 1, blocked.stderr)
            self.assertFalse((root / "data" / "ingested").exists())
            partial = subprocess.run(command, capture_output=True)
            self.assertEqual(partial.returncode, 2, partial.stderr)
            self.assertEqual(read_json(root / "reports" / "ingestion_latest.json")["status"], "SUCCESS_WITH_QUARANTINE")


if __name__ == "__main__":
    unittest.main()
