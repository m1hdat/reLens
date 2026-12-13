"""Orchestration correctness, stale-output prevention and actual child-crash recovery."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'scripts'))
import run_pipeline as pipeline
from test_audit_dataset import fixture_project
from test_validate_records import dirty_project


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


class PipelineTests(unittest.TestCase):
    def test_success_rerun_records_two_runs_and_reuses_same_builds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            first, second = pipeline.run_pipeline(root), pipeline.run_pipeline(root)
            self.assertEqual(first['status'], 'SUCCESS_WITH_WARNINGS')
            self.assertEqual(second['status'], 'SUCCESS_WITH_WARNINGS')
            self.assertNotEqual(first['run_id'], second['run_id'])
            self.assertEqual(first['outputs'], second['outputs'])
            self.assertEqual(second['stages'][1]['result']['action'], 'REUSED')
            self.assertEqual(second['stages'][2]['result']['action'], 'REUSED')
            self.assertEqual(read(root / 'reports/pipeline_latest.json')['run_id'], second['run_id'])
            for run in [first, second]:
                folder = root / run['report_directory']
                events = [json.loads(line) for line in (folder / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
                self.assertEqual([e['sequence'] for e in events], list(range(1, len(events) + 1)))
                self.assertEqual(events[-1]['event'], 'run_finished')
                self.assertEqual([s['status'] for s in run['stages']], ['SUCCEEDED'] * 3)
            self.assertFalse((root / 'reports/pipeline.lock').exists())

    def test_new_source_failure_is_not_reported_as_previous_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            old = pipeline.run_pipeline(root)
            path = root / 'data/Train.csv'
            original = path.read_bytes()
            path.write_bytes(original + b'\r\n')
            with patch.object(pipeline, 'run_serving') as serving:
                failed = pipeline.run_pipeline(root)
                serving.assert_not_called()
            self.assertEqual(failed['status'], 'FAILED')
            self.assertEqual([s['status'] for s in failed['stages']], ['FAILED', 'SKIPPED', 'SKIPPED'])
            self.assertEqual(failed['outputs'], {})
            self.assertEqual(read(root / 'reports/pipeline_latest.json')['status'], 'FAILED')
            self.assertEqual(read(root / 'reports/serving_latest.json')['serving_id'], old['outputs']['serving_id'])
            path.write_bytes(original)
            recovered = pipeline.run_pipeline(root)
            self.assertEqual(recovered['outputs'], old['outputs'])
            self.assertEqual(recovered['stages'][1]['result']['action'], 'REUSED')

    def test_stage_exception_stops_dependencies_and_keeps_error_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            with patch.object(pipeline, 'run_ingestion', side_effect=OSError('simulated storage failure')):
                with patch.object(pipeline, 'run_serving') as serving:
                    result = pipeline.run_pipeline(root)
                    serving.assert_not_called()
            self.assertEqual([s['status'] for s in result['stages']], ['SUCCEEDED', 'FAILED', 'SKIPPED'])
            self.assertIn('simulated storage failure', (root / result['report_directory'] / 'error.log').read_text())
            self.assertFalse((root / 'reports/pipeline.lock').exists())

    def test_partial_ingestion_never_reaches_serving(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dirty_project(root)
            with patch.object(pipeline, 'run_serving') as serving:
                result = pipeline.run_pipeline(root, quarantine_invalid=True)
                serving.assert_not_called()
            self.assertEqual(result['status'], 'PARTIAL')
            self.assertEqual(result['stages'][0]['result']['summary']['status'], 'FAIL')
            self.assertEqual(result['stages'][1]['result']['integrity']['quarantined_records'], 6)
            self.assertEqual(result['stages'][2]['status'], 'SKIPPED')
            self.assertNotIn('serving_id', result['outputs'])

    def test_strict_warning_blocks_at_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            result = pipeline.run_pipeline(root, fail_on_warn=True)
            self.assertEqual(result['status'], 'FAILED')
            self.assertEqual(result['stages'][0]['result']['summary']['fail_checks'], 0)
            self.assertEqual(result['stages'][1]['status'], 'SKIPPED')

    def test_live_owner_cannot_be_displaced_and_latest_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            reports = root / 'reports'
            reports.mkdir()
            owner = {'run_id': '20200101T000000Z-aaaaaaaaaaaa', 'pid': os.getpid(),
                     'process_creation': pipeline.process_identity(os.getpid())['creation']}
            (reports / 'pipeline.lock').write_text(json.dumps(owner))
            latest = {'run_id': owner['run_id'], 'status': 'RUNNING'}
            (reports / 'pipeline_latest.json').write_text(json.dumps(latest))
            before = (reports / 'pipeline.lock').read_bytes()
            result = pipeline.run_pipeline(root, recover_stale=True)
            self.assertEqual(result['status'], 'BLOCKED')
            self.assertEqual(read(reports / 'pipeline_latest.json'), latest)
            self.assertEqual((reports / 'pipeline.lock').read_bytes(), before)
            self.assertEqual(read(root / result['report_directory'] / 'run.json')['status'], 'BLOCKED')

    def test_actual_child_crash_leaves_lock_then_recovery_reuses_ingestion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            code = "import os,sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import run_pipeline as p;p.run_serving=lambda *a,**kw:os._exit(77);p.run_pipeline(Path(sys.argv[2]))"
            crashed = subprocess.run([sys.executable, '-X', 'utf8', '-c', code, str(PROJECT / 'scripts'), str(root)], capture_output=True)
            self.assertEqual(crashed.returncode, 77, crashed.stderr)
            owner = read(root / 'reports/pipeline.lock')
            previous = root / 'reports/pipeline_runs' / owner['run_id'] / 'run.json'
            self.assertEqual(read(previous)['stages'][2]['status'], 'RUNNING')
            result = pipeline.run_pipeline(root, recover_stale=True)
            self.assertEqual(result['status'], 'SUCCESS_WITH_WARNINGS')
            self.assertEqual(result['recovered_run_id'], owner['run_id'])
            self.assertEqual(read(previous)['status'], 'INTERRUPTED')
            self.assertEqual(read(previous)['stages'][2]['status'], 'INTERRUPTED')
            self.assertEqual(result['stages'][1]['result']['action'], 'REUSED')
            self.assertFalse((root / 'reports/pipeline.lock').exists())

    def test_keyboard_interrupt_is_logged_and_releases_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            with patch.object(pipeline, 'run_ingestion', side_effect=KeyboardInterrupt):
                result = pipeline.run_pipeline(root)
            self.assertEqual(result['status'], 'INTERRUPTED')
            self.assertEqual(result['stages'][1]['status'], 'INTERRUPTED')
            self.assertEqual(result['stages'][2]['status'], 'SKIPPED')
            self.assertFalse((root / 'reports/pipeline.lock').exists())

    def test_cli_runs_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture_project(root)
            for name in ['ingest_dataset.py', 'validate_records.py', 'build_serving.py', 'run_pipeline.py']:
                shutil.copyfile(PROJECT / 'scripts' / name, root / 'scripts' / name)
            process = subprocess.run([sys.executable, '-X', 'utf8', str(root / 'scripts/run_pipeline.py')], cwd=root / 'docs', capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(read(root / 'reports/pipeline_latest.json')['status'], 'SUCCESS_WITH_WARNINGS')


if __name__ == '__main__':
    unittest.main()
