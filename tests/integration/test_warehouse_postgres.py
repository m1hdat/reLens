"""Real PostgreSQL tests, isolated in a disposable, randomly named database."""
import os
import sys
import tempfile
import subprocess
import json
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))

ENABLED = os.environ.get('REVIEWLENS_TEST_POSTGRES') == '1'
if ENABLED:
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    import warehouse_db as w
    from warehouse_quality import check_warehouse
    from ingest_dataset import run_ingestion
    from test_audit_dataset import fixture_project


def event(seq=1, version=1, **kwargs):
    return {'event_id': f'e{seq}', 'event_sequence': seq, 'source_review_id': 'r1',
            'source_version': version, 'comment': f'Pin tốt v{version}',
            'n_star': 5, 'operation': 'upsert', **kwargs}


@unittest.skipUnless(ENABLED, 'Run scripts/verify_warehouse.py to enable real PostgreSQL checks')
class WarehousePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = w.connect()
        cls.addClassCleanup(cls.admin.close)
        cls.dbname = 'reviewlens_test_' + uuid.uuid4().hex
        cls.admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(cls.dbname)))
        cls.addClassCleanup(cls.drop_database)
        configured = os.environ.get('REVIEWLENS_DSN') or w.local_config().get('REVIEWLENS_DSN')
        cls.dsn = make_conninfo(configured, dbname=cls.dbname)
        with psycopg.connect(cls.dsn, autocommit=True) as conn:
            w.migrate(conn)
        cls.fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.fixture.cleanup)
        cls.root = Path(cls.fixture.name)
        fixture_project(cls.root)
        run_ingestion(cls.root)

    @classmethod
    def drop_database(cls):
        # Never drop a configured database; only the exact name generated here.
        if not cls.dbname.startswith('reviewlens_test_') or len(cls.dbname) != 48:
            raise RuntimeError('Unsafe disposable database name')
        try:
            cls.admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(cls.dbname)))
        finally:
            cls.admin.close()

    def setUp(self):
        self.conn = psycopg.connect(self.dsn, autocommit=True)
        self.addCleanup(self.conn.close)
        self.assertEqual(self.conn.info.dbname, self.dbname)
        self.conn.execute('TRUNCATE core.dataset_snapshot, sim.source CASCADE')
        self.source = 'synthetic_integration'

    def batch(self, name, events, **kwargs):
        return w.ingest_batch(self.conn, self.source, name, events, **kwargs)

    def scalar(self, query):
        return self.conn.execute(query).fetchone()[0]

    def test_snapshot_rerun_and_marts_reconcile(self):
        first = w.load_snapshot(self.root, conn=self.conn)
        second = w.load_snapshot(self.root, conn=self.conn)
        self.assertEqual(first['action'], 'CREATED')
        self.assertEqual(second['action'], 'REUSED_SNAPSHOT')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM core.benchmark_review'), 3)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM core.benchmark_label'), 6)
        self.assertEqual(check_warehouse(self.conn, self.root)['status'], 'PASSED')

    def test_snapshot_copy_failure_rolls_back_then_recovers(self):
        with self.assertRaises(w.WarehouseError):
            w.load_snapshot(self.root, conn=self.conn, fail_after_reviews=True)
        for table in ['core.dataset_snapshot', 'core.benchmark_review', 'core.benchmark_label', 'ops.snapshot_load']:
            self.assertEqual(self.scalar('SELECT COUNT(*) FROM ' + table), 0)
        self.assertEqual(w.load_snapshot(self.root, conn=self.conn)['action'], 'CREATED')

    def test_corrupted_snapshot_fails_quality_and_rerun(self):
        w.load_snapshot(self.root, conn=self.conn)
        self.conn.execute("UPDATE core.benchmark_review SET comment='corrupted'")
        with self.assertRaises(w.WarehouseError):
            check_warehouse(self.conn, self.root)
        with self.assertRaises(w.WarehouseError):
            w.load_snapshot(self.root, conn=self.conn)

    def test_batch_replay_and_duplicate_event_do_not_duplicate_rows(self):
        self.batch('b1', [event()])
        self.assertEqual(self.batch('b1', [event()])['action'], 'REUSED')
        self.assertEqual(self.batch('b2', [event()])['duplicate_events'], 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.event_ledger'), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.review_current'), 1)

    def test_changed_batch_bytes_rejected(self):
        self.batch('b1', [event()])
        with self.assertRaises(w.WarehouseError):
            self.batch('b1', [event(comment='changed')])
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.batch'), 1)

    def test_late_sequence_processed_and_old_version_cannot_overwrite(self):
        self.batch('b10', [event(10, 2)])
        self.assertEqual(self.batch('b5', [event(5, 1)])['stale'], 1)
        # Lower sequence with a newer source version is still valid: watermark is not a filter.
        self.assertEqual(self.batch('b6', [event(6, 3)])['updated'], 1)
        self.assertEqual(self.scalar('SELECT source_version FROM sim.review_current'), 3)
        self.assertEqual(self.scalar('SELECT max_committed_event_sequence FROM sim.watermark'), 10)

    def test_delete_tombstone_and_late_update(self):
        self.batch('b1', [event()])
        self.batch('b2', [event(2, 3, operation='delete')])
        self.batch('b3', [event(3, 2)])
        self.assertTrue(self.scalar('SELECT is_deleted FROM sim.review_current'))
        self.assertEqual(self.scalar('SELECT source_version FROM sim.review_current'), 3)

    def test_quarantine_accounting_and_conflicting_version(self):
        self.batch('b1', [event()])
        result = self.batch('b2', [event(2, 1, comment='conflict'), event(3, 2, operation=[]), event(4, 2)])
        self.assertEqual(result['quarantined'], 2)
        self.assertEqual(result['updated'], 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.quarantine'), 2)

    def test_batch_failure_rolls_back_every_table_and_watermark(self):
        self.batch('b1', [event()])
        with self.assertRaises(w.WarehouseError):
            self.batch('b2', [event(2, 2), event(3, 3)], fail_after_events=1)
        self.assertEqual(self.scalar('SELECT source_version FROM sim.review_current'), 1)
        self.assertEqual(self.scalar('SELECT max_committed_event_sequence FROM sim.watermark'), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.review_history'), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.batch'), 1)
        self.assertEqual(self.batch('b2', [event(2, 2), event(3, 3)])['updated'], 2)

    def test_event_collision_rolls_back_prior_events_in_batch(self):
        self.batch('b1', [event()])
        with self.assertRaises(w.WarehouseError):
            self.batch('b2', [event(2, 2), event(1, 3)])
        self.assertEqual(self.scalar('SELECT source_version FROM sim.review_current'), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.event_ledger'), 1)

    def test_concurrent_same_batch_commits_once(self):
        barrier = threading.Barrier(2)
        def worker(_):
            with psycopg.connect(self.dsn, autocommit=True) as conn:
                barrier.wait(timeout=10)
                return w.ingest_batch(conn, self.source, 'same', [event()])['action']
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(worker, range(2))), ['COMMITTED', 'REUSED'])
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.batch'), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.event_ledger'), 1)

    def test_migration_checksum_drift_is_rejected(self):
        self.conn.execute("UPDATE ops.schema_migrations SET checksum='changed' WHERE version=1")
        try:
            with self.assertRaises(w.WarehouseError):
                w.migrate(self.conn)
        finally:
            from audit_dataset import sha256
            self.conn.execute('UPDATE ops.schema_migrations SET checksum=%s WHERE version=1',
                              (sha256((ROOT / 'sql/001_warehouse.sql').read_bytes()),))

    def test_sql_contract_rejects_invalid_aspect_sentiment(self):
        w.load_snapshot(self.root, conn=self.conn)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.conn.execute("UPDATE core.benchmark_label SET sentiment='Neutral' WHERE aspect='OTHERS'")

    def test_quality_rejects_missing_load_lineage(self):
        w.load_snapshot(self.root, conn=self.conn)
        self.conn.execute('DELETE FROM ops.snapshot_load')
        with self.assertRaises(w.WarehouseError):
            check_warehouse(self.conn, self.root)

    def test_incremental_cli_exit_codes_and_replay(self):
        env = {**os.environ, 'REVIEWLENS_DSN': self.dsn}
        with tempfile.TemporaryDirectory() as tmp:
            def run(number, expected_code):
                process = subprocess.run([sys.executable, '-X', 'utf8', str(ROOT / 'scripts/ingest_incremental.py'),
                    '--source', self.source, '--batch-id', f'b{number}',
                    '--input', str(ROOT / f'examples/incremental/batch-00{number}.json'),
                    '--report', str(Path(tmp) / 'report.json')], env=env, capture_output=True, text=True, encoding='utf-8', timeout=30)
                self.assertEqual(process.returncode, expected_code)
                return json.loads(process.stdout)
            self.assertEqual(run(1, 0)['action'], 'COMMITTED')
            second = run(2, 2)
            self.assertEqual((second['stale'], second['updated'], second['quarantined']), (1, 1, 1))
            self.assertEqual(run(2, 2)['action'], 'REUSED')
            self.assertEqual(self.scalar('SELECT COUNT(*) FROM sim.review_current'), 2)


if __name__ == '__main__':
    unittest.main()
