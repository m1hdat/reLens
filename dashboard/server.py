"""Read-only ReviewLens dashboard. Start: python -X utf8 dashboard/server.py"""
import argparse
import json
import math
import sys
import unicodedata
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from audit_dataset import ASPECTS, SENTIMENTS, SPLITS, sha256
from build_serving import load_ingestion, read_jsonl
from ingest_dataset import json_bytes

ASPECT_NAMES = {"GENERAL": "Tổng quan", "PERFORMANCE": "Hiệu năng", "BATTERY": "Pin",
                "FEATURES": "Tính năng", "CAMERA": "Camera", "PRICE": "Giá bán",
                "SER&ACC": "Dịch vụ & phụ kiện", "DESIGN": "Thiết kế", "SCREEN": "Màn hình",
                "STORAGE": "Bộ nhớ", "OTHERS": "Nội dung khác"}
UI_DIR = Path(__file__).resolve().parent


def search_key(text):
    return unicodedata.normalize("NFC", text).casefold()


class DashboardData:
    """Immutable in-memory indexes, loaded from one verified serving artifact."""
    def __init__(self, root=ROOT):
        root = Path(root).resolve()
        self.root = root
        latest = json.loads((root / "reports/serving_latest.json").read_text(encoding="utf-8"))
        if latest.get("status") != "SUCCESS" or latest.get("published") is not True:
            raise ValueError("Serving latest không SUCCESS; hãy xuất serving build trước.")
        sid = latest["serving_id"]
        import re
        if not re.fullmatch(r"[0-9a-f]{64}", sid) or latest["output_directory"] != f"data/serving/v1/{sid}":
            raise ValueError("Serving ID/path không hợp lệ.")
        folder = root / latest["output_directory"]
        if folder.is_symlink() or not folder.resolve().is_relative_to(root):
            raise ValueError("Serving path không hợp lệ.")
        manifest = json.loads((folder / "serving_manifest.json").read_bytes())
        if manifest["serving_id"] != sid or sha256(json_bytes(manifest["recipe"])) != sid:
            raise ValueError("Serving manifest/recipe không khớp ID.")
        expected_files = {"label_schema.json", "lineage.jsonl", "dashboard/reviews.jsonl", "dashboard/evidence.jsonl",
                          "dashboard/aspect_sentiment_counts.jsonl", "dashboard/overview.json"}
        expected_files |= {f"model/{s}/{name}.jsonl" for s in SPLITS for name in ["features", "targets"]}
        if set(manifest["files"]) != expected_files:
            raise ValueError("Serving manifest thiếu/thừa file.")
        captured = {}
        for name in sorted(expected_files):
            path = folder / name
            if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
                raise ValueError("Serving file path không hợp lệ.")
            raw = path.read_bytes()
            meta = manifest["files"][name]
            if len(raw) != meta["bytes"] or sha256(raw) != meta["sha256"]:
                raise ValueError("Serving file không toàn vẹn: " + name)
            if name.startswith("dashboard/") or name in {"lineage.jsonl", "label_schema.json"}:
                captured[name] = raw
        _, _, ingestion, _, audit = load_ingestion(root, manifest["recipe"]["ingestion_build_id"])
        if manifest["source_audit_report_id"] != audit["report_id"]:
            raise ValueError("Serving và ingestion không cùng audit.")
        self.manifest, self.ingestion, self.audit = manifest, ingestion, audit
        self.source_manifest = json.loads((root / "data/source_manifest.json").read_bytes())
        self.schema = json.loads(captured["label_schema.json"])
        self.lineage = {r["review_id"]: r for r in read_jsonl(captured["lineage.jsonl"], "lineage")}
        annotations = defaultdict(list)
        for row in read_jsonl(captured["dashboard/evidence.jsonl"], "evidence"):
            if row["label_origin"] != "dataset_annotation":
                raise ValueError("Dashboard này chỉ hỗ trợ dataset_annotation.")
            annotations[row["review_id"]].append({"aspect": row["aspect"], "sentiment": row["sentiment"]})
        self.reviews = []
        self.by_id, self.by_source = {}, {}
        for row in read_jsonl(captured["dashboard/reviews.jsonl"], "reviews"):
            rid = row["review_id"]
            item = {**row, "annotations": annotations[rid], "source_index": self.lineage[rid]["source_index"],
                    "character_count": len(row["comment"]), "label_origin": "dataset_annotation"}
            item["_search"] = search_key(row["comment"])
            self.reviews.append(item)
            self.by_id[rid] = item
            self.by_source[(row["split"], item["source_index"])] = item
        if len(self.reviews) != sum(manifest["counts"]["reviews_per_split"].values()):
            raise ValueError("Số review dashboard không khớp manifest.")
        self.summary_cache = {split: self.summarize(split) for split in SPLITS + ["All"]}

    @staticmethod
    def public(row):
        return {k: v for k, v in row.items() if not k.startswith("_")}

    def parse_filters(self, params):
        values = {key: params.get(key, [default])[0] for key, default in
                  [("split", "Train"), ("aspect", "All"), ("sentiment", "All"), ("rating", "All"),
                   ("q", ""), ("sort", "source"), ("page", "1"), ("page_size", "10")]}
        for key, allowed in [("split", SPLITS + ["All"]), ("aspect", ASPECTS + ["OTHERS", "All"]),
                             ("sentiment", SENTIMENTS + ["All"]), ("rating", [str(i) for i in range(1, 6)] + ["All"]),
                             ("sort", ["source", "rating_desc", "rating_asc", "most_aspects", "longest"])]:
            if values[key] not in allowed:
                raise ValueError("Bộ lọc không hợp lệ: " + key)
        if len(values["q"]) > 200:
            raise ValueError("Tìm kiếm tối đa 200 ký tự.")
        values["page"] = int(values["page"])
        values["page_size"] = int(values["page_size"])
        if values["page"] < 1 or not 1 <= values["page_size"] <= 50:
            raise ValueError("Phân trang không hợp lệ.")
        return values

    def select(self, filters):
        selected = []
        query = search_key(filters["q"].strip())
        for row in self.reviews:
            if filters["split"] != "All" and row["split"] != filters["split"]:
                continue
            if filters["rating"] != "All" and row["n_star"] != int(filters["rating"]):
                continue
            if query and query not in row["_search"]:
                continue
            if not any((filters["aspect"] == "All" or a["aspect"] == filters["aspect"])
                       and (filters["sentiment"] == "All" or a["sentiment"] == filters["sentiment"])
                       for a in row["annotations"]):
                continue
            selected.append(row)
        sort = filters["sort"]
        if sort == "rating_desc":
            selected.sort(key=lambda r: -r["n_star"])
        elif sort == "rating_asc":
            selected.sort(key=lambda r: r["n_star"])
        elif sort == "most_aspects":
            selected.sort(key=lambda r: -len(r["annotations"]))
        elif sort == "longest":
            selected.sort(key=lambda r: -r["character_count"])
        return selected

    def summarize(self, split):
        if split not in SPLITS + ["All"]:
            raise ValueError("Split không hợp lệ.")
        reviews = [r for r in self.reviews if split == "All" or r["split"] == split]
        support, sentiments = Counter(), Counter()
        by_aspect = defaultdict(Counter)
        for row in reviews:
            for annotation in row["annotations"]:
                aspect, sentiment = annotation["aspect"], annotation["sentiment"]
                support[aspect] += 1
                if sentiment is not None:
                    sentiments[sentiment] += 1
                    by_aspect[aspect][sentiment] += 1
        count = len(reviews)
        return {"split": split, "reviews": count, "annotations": sum(support.values()),
                "sentiment_annotations": sum(sentiments.values()), "sentiments": {s: sentiments[s] for s in SENTIMENTS},
                "others": support["OTHERS"], "multi_aspect_reviews": sum(len(r["annotations"]) > 1 for r in reviews),
                "rating_counts": {str(i): sum(r["n_star"] == i for r in reviews) for i in range(1, 6)},
                "aspects": [{"aspect": a, "name": ASPECT_NAMES[a], "count": support[a],
                             "review_percentage": round(100 * support[a] / count, 3) if count else 0,
                             "sentiments": None if a == "OTHERS" else {s: by_aspect[a][s] for s in SENTIMENTS}}
                            for a in ASPECTS + ["OTHERS"]], "label_origin": "dataset_annotation"}

    def detail(self, rid):
        if rid not in self.by_id:
            raise KeyError("Không tìm thấy review.")
        row = self.by_id[rid]
        flags = {"non_nfc": row["comment"] != unicodedata.normalize("NFC", row["comment"]),
                 "multiline": "\n" in row["comment"] or "\r" in row["comment"]}
        return {**self.public(row), "lineage": self.lineage[rid], "flags": flags}

    def quality(self):
        audit = self.audit
        pairs = []
        for kind, items in audit["duplicates"]["pairs"].items():
            for pair in items:
                sides = {}
                for side in ["left", "right"]:
                    ref = pair[side]
                    record = self.by_source[(ref["split"], ref["source_index"])]
                    sides[side] = {**ref, "review_id": record["review_id"], "comment": record["comment"]}
                pairs.append({"kind": kind, "jaccard": pair.get("jaccard"),
                              "cross_split": pair["left"]["split"] != pair["right"]["split"], **sides})
        return {"scope": "All", "summary": audit["summary"], "checks": audit["checks"],
                "splits": {s: {"rows": v["rows"], "text_profile": v["text_profile"],
                               "date_counts": v["date_counts"], "errors": v["errors"]} for s, v in audit["splits"].items()},
                "duplicates": {"counts": audit["duplicates"]["counts"], "pairs": pairs},
                "paper_differences": audit["paper_differences"], "paper_internal_issues": audit["paper_internal_issues"],
                "low_train_support": {k: n for k, n in audit["splits"]["Train"]["label_counts"].items() if n < 30},
                "provenance_unknowns": audit["provenance_unknowns"],
                "validation": self.ingestion["validation"]}

    def provenance(self):
        return {"serving_id": self.manifest["serving_id"], "ingestion_build_id": self.ingestion["build_id"],
                "snapshot_id": self.source_manifest["local_snapshot_id"], "audit_report_id": self.audit["report_id"],
                "source_files": self.source_manifest["files"], "provenance": self.source_manifest["provenance"],
                "serving_files": self.manifest["files"], "schema": self.schema,
                "benchmark_comparability": self.manifest["benchmark_comparability"], "model_trained": False,
                "label_origin": "dataset_annotation", "counts": self.manifest["counts"]}

    def runs(self):
        folder = self.root / 'reports' / 'pipeline_runs'
        records = []
        if folder.exists():
            for path in sorted(folder.glob('*/run.json'), reverse=True)[:20]:
                if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
                    continue
                record = json.loads(path.read_text(encoding='utf-8'))
                records.append({key: record.get(key) for key in ['run_id', 'status', 'started_at', 'finished_at', 'duration_ms', 'outputs']}
                               | {'stages': [{'name': s['name'], 'status': s['status'], 'action': s.get('result', {}).get('action')}
                                             for s in record['stages']]})
        return {'displayed_serving_id': self.manifest['serving_id'], 'runs': records}

    def run_detail(self, run_id):
        import re
        if not re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{12}', run_id):
            raise ValueError('Run ID không hợp lệ.')
        path = self.root / 'reports' / 'pipeline_runs' / run_id / 'run.json'
        if not path.exists():
            raise KeyError('Không tìm thấy lần chạy.')
        if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError('Đường dẫn run không hợp lệ.')
        return json.loads(path.read_text(encoding='utf-8'))


def make_handler(data):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, body, status=200, content_type="application/json; charset=utf-8", download=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urlsplit(self.path)
            path, params = unquote(url.path), parse_qs(url.query, keep_blank_values=True)
            try:
                if path == "/api/meta":
                    value = {"serving_id": data.manifest["serving_id"], "label_origin": "dataset_annotation",
                             "model_trained": False, "split_counts": data.manifest["counts"]["reviews_per_split"],
                             "aspect_names": ASPECT_NAMES, "audit_summary": data.audit["summary"]}
                elif path == "/api/summary":
                    split = params.get("split", ["Train"])[0]
                    if split not in data.summary_cache:
                        raise ValueError("Split không hợp lệ.")
                    value = data.summary_cache[split]
                elif path in {"/api/reviews", "/api/export"}:
                    filters = data.parse_filters(params)
                    selected = data.select(filters)
                    if path == "/api/export":
                        value = {"serving_id": data.manifest["serving_id"], "label_origin": "dataset_annotation",
                                 "filters": {k: v for k, v in filters.items() if k not in {"page", "page_size"}},
                                 "total": len(selected), "reviews": [data.public(r) for r in selected]}
                        self.send(json_bytes(value), download="reviewlens-annotations.json")
                        return
                    pages = max(1, math.ceil(len(selected) / filters["page_size"]))
                    page = min(filters["page"], pages)
                    start = (page - 1) * filters["page_size"]
                    value = {"total": len(selected), "page": page, "pages": pages,
                             "page_size": filters["page_size"], "filters": filters,
                             "reviews": [data.public(r) for r in selected[start:start + filters["page_size"]]]}
                elif path.startswith("/api/review/"):
                    value = data.detail(path.removeprefix("/api/review/"))
                elif path == "/api/quality":
                    value = data.quality()
                elif path == "/api/provenance":
                    value = data.provenance()
                elif path == '/api/runs':
                    value = data.runs()
                elif path.startswith('/api/run/'):
                    value = data.run_detail(path.removeprefix('/api/run/'))
                else:
                    assets = {"/": ("index.html", "text/html; charset=utf-8"),
                              "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                              "/styles.css": ("styles.css", "text/css; charset=utf-8"),
                              "/favicon.svg": ("favicon.svg", "image/svg+xml")}
                    if path not in assets:
                        self.send(json_bytes({"error": "Không tìm thấy."}), 404)
                        return
                    name, mime = assets[path]
                    self.send((UI_DIR / name).read_bytes(), content_type=mime)
                    return
                self.send(json_bytes(value))
            except KeyError:
                self.send(json_bytes({"error": "Không tìm thấy bản ghi."}), 404)
            except (ValueError, TypeError) as exc:
                self.send(json_bytes({"error": str(exc)}), 400)
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port phải từ 1 đến 65535.")
    try:
        data = DashboardData()
        with ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(data)) as server:
            print(f"ReviewLens VN: http://127.0.0.1:{args.port}", flush=True)
            print(f"Verified serving: {data.manifest['serving_id']} | annotations only | Ctrl+C to stop", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    except (ValueError, OSError, KeyError) as exc:
        print(f"Dashboard could not start: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
