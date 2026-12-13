"""Read-only API correctness, filter semantics and verified artifact loading."""
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "scripts"))
from dashboard.server import DashboardData, make_handler, search_key
from ingest_dataset import run_ingestion
from build_serving import run_serving
from test_audit_dataset import fixture_project


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        fixture_project(cls.root)
        run_ingestion(cls.root)
        cls.serving = run_serving(cls.root)
        cls.data = DashboardData(cls.root)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.data))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(timeout=3)
        cls.temporary.cleanup()

    def get(self, path):
        with urlopen(self.base + path, timeout=5) as response:
            return json.load(response)

    def test_summary_denominator_excludes_others_from_sentiment(self):
        result = self.get('/api/summary?split=All')
        self.assertEqual(result['reviews'], 3)
        self.assertEqual(result['annotations'], 6)
        self.assertEqual(result['sentiment_annotations'], 3)
        self.assertEqual(result['sentiments']['Positive'], 3)
        self.assertEqual(result['others'], 3)
        self.assertEqual(result['label_origin'], 'dataset_annotation')

    def test_aspect_and_sentiment_must_match_same_annotation(self):
        data = object.__new__(DashboardData)
        data.reviews = [
            {'review_id': 'a', 'split': 'Train', 'n_star': 5, '_search': search_key('Pin yếu, camera đẹp'),
             'annotations': [{'aspect': 'BATTERY', 'sentiment': 'Negative'}, {'aspect': 'CAMERA', 'sentiment': 'Positive'}]},
            {'review_id': 'b', 'split': 'Train', 'n_star': 2, '_search': search_key('Pin tốt camera mờ'),
             'annotations': [{'aspect': 'BATTERY', 'sentiment': 'Positive'}, {'aspect': 'CAMERA', 'sentiment': 'Negative'}]},
            {'review_id': 'c', 'split': 'Test', 'n_star': 3, '_search': 'khác',
             'annotations': [{'aspect': 'OTHERS', 'sentiment': None}]},
        ]
        filters = data.parse_filters({'aspect': ['BATTERY'], 'sentiment': ['Positive']})
        self.assertEqual([r['review_id'] for r in data.select(filters)], ['b'])
        filters = data.parse_filters({'q': ['PIN YẾU']})
        self.assertEqual([r['review_id'] for r in data.select(filters)], ['a'])
        filters = data.parse_filters({'split': ['All'], 'aspect': ['OTHERS'], 'sentiment': ['Negative']})
        self.assertEqual(data.select(filters), [])

    def test_pagination_validation_and_no_internal_fields(self):
        first = self.get('/api/reviews?split=All&page_size=1&page=1')
        second = self.get('/api/reviews?split=All&page_size=1&page=2')
        self.assertEqual(first['total'], 3)
        self.assertEqual(first['pages'], 3)
        self.assertNotEqual(first['reviews'][0]['review_id'], second['reviews'][0]['review_id'])
        self.assertNotIn('_search', first['reviews'][0])
        clamped = self.get('/api/reviews?split=All&page_size=1&page=999')
        self.assertEqual(clamped['page'], 3)
        for query in ['page=0', 'page_size=51', 'split=INVALID', 'sentiment=Happy', 'rating=6']:
            with self.subTest(query=query), self.assertRaises(HTTPError) as error:
                self.get('/api/reviews?' + query)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()

    def test_details_and_quality_have_traceable_scope(self):
        record = self.get('/api/reviews')['reviews'][0]
        detail = self.get('/api/review/' + record['review_id'])
        self.assertEqual(detail['comment'], record['comment'])
        self.assertEqual(detail['lineage']['source_index'], '0')
        self.assertEqual(detail['lineage']['source_file'], 'data/Train.csv')
        self.assertEqual(detail['label_origin'], 'dataset_annotation')
        quality = self.get('/api/quality?split=Train')
        self.assertEqual(quality['scope'], 'All')
        self.assertEqual(quality['summary']['rows_read'], 3)
        self.assertEqual(quality['validation']['quarantined_records'], 0)

    def test_export_is_full_filtered_annotation_json_not_current_page(self):
        with urlopen(self.base + '/api/export?split=All&page_size=1') as response:
            result = json.load(response)
            self.assertIn('attachment', response.headers['Content-Disposition'])
            self.assertEqual(result['total'], len(result['reviews']))
            self.assertEqual(len(result['reviews']), 3)
            self.assertEqual(result['label_origin'], 'dataset_annotation')
            self.assertNotIn('page_size', result['filters'])

    def test_static_whitelist_does_not_expose_project_files(self):
        for path in ['/data/Train.csv', '/../README.md', '/%2e%2e/data/source_manifest.json', '/api/review/not-found']:
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                self.get(path)
            self.assertEqual(error.exception.code, 404)
            error.exception.close()
        with urlopen(self.base + '/app.js') as response:
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
            self.assertIn("default-src 'self'", response.headers['Content-Security-Policy'])

    def test_modified_serving_is_rejected_at_startup(self):
        path = self.root / self.serving['output_directory'] / 'dashboard' / 'reviews.jsonl'
        original = path.read_bytes()
        try:
            path.write_bytes(original + b'\n')
            with self.assertRaisesRegex(ValueError, 'không toàn vẹn'):
                DashboardData(self.root)
        finally:
            path.write_bytes(original)

    def test_provenance_explicitly_reports_no_model(self):
        result = self.get('/api/provenance')
        self.assertFalse(result['model_trained'])
        self.assertEqual(result['serving_id'], self.serving['serving_id'])
        self.assertEqual(result['benchmark_comparability'], 'upstream_unverified')
        self.assertEqual(len(result['source_files']), 4)

    def test_pipeline_history_is_scoped_to_run_records(self):
        self.assertEqual(self.get('/api/runs')['runs'], [])
        with self.assertRaises(HTTPError) as error:
            self.get('/api/run/invalid-id')
        self.assertEqual(error.exception.code, 400)
        error.exception.close()
        with self.assertRaises(HTTPError) as error:
            self.get('/api/run/20200101T000000Z-aaaaaaaaaaaa')
        self.assertEqual(error.exception.code, 404)
        error.exception.close()


if __name__ == '__main__':
    unittest.main()
