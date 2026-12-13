"""Fail-fast orchestration tests; PostgreSQL behavior has a separate real suite."""
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import run_de_pipeline as de


class DEOrchestrationTests(unittest.TestCase):
    def test_blocked_files_never_open_database(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(de, 'run_pipeline', return_value={
            'run_id': 'fixture', 'status': 'BLOCKED', 'outputs': {}}), patch.object(de, 'connect') as connect:
            result = de.run_de(Path(tmp))
            self.assertEqual(result['status'], 'FAILED')
            connect.assert_not_called()
            self.assertEqual(result['stages'][1]['status'], 'SKIPPED')

    def test_load_failure_skips_quality_and_publishes_failed_latest(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(de, 'run_pipeline', return_value={
            'run_id': 'fixture', 'status': 'SUCCESS', 'outputs': {'ingestion_build_id': 'exact-build'}}), \
            patch.object(de, 'connect', return_value=nullcontext(object())), \
            patch.object(de, 'load_snapshot', side_effect=ValueError('sensitive detail')), \
            patch.object(de, 'check_warehouse') as quality:
            result = de.run_de(Path(tmp))
            self.assertEqual(result['status'], 'FAILED')
            quality.assert_not_called()
            text = (Path(tmp) / 'reports/de_latest.json').read_text()
            self.assertNotIn('sensitive detail', text)
            self.assertEqual(result['stages'][2]['status'], 'SKIPPED')

    def test_explicit_build_id_is_passed_to_load_and_quality(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(de, 'run_pipeline', return_value={
            'run_id': 'fixture', 'status': 'SUCCESS_WITH_WARNINGS', 'outputs': {'ingestion_build_id': 'exact-build'}}), \
            patch.object(de, 'connect', return_value=nullcontext('connection')), \
            patch.object(de, 'load_snapshot', return_value={}) as load, \
            patch.object(de, 'check_warehouse', return_value={}) as quality:
            root = Path(tmp)
            result = de.run_de(root)
            load.assert_called_once_with(root, 'exact-build', conn='connection')
            quality.assert_called_once_with('connection', root, 'exact-build')
            self.assertEqual(result['status'], 'SUCCESS_WITH_WARNINGS')
