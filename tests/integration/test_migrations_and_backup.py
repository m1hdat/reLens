"""Migration history and backup drill against real PostgreSQL in a disposable database."""
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))

ENABLED = os.environ.get('REVIEWLENS_TEST_POSTGRES') == '1'
if ENABLED:
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    import backup_restore as b
    import warehouse_db as w
    from ingest_dataset import run_ingestion
    from test_audit_dataset import fixture_project


@unittest.skipUnless(ENABLED, 'Run scripts/verify_warehouse.py to enable real PostgreSQL checks')
class DisposableDatabaseCase(unittest.TestCase):
    def setUp(self):
        base = os.environ.get('REVIEWLENS_DSN') or w.local_config().get('REVIEWLENS_DSN')
        self.dbname = 'reviewlens_test_' + uuid.uuid4().hex
        self.dsn = make_conninfo(base, dbname=self.dbname)
        self.admin = psycopg.connect(base, autocommit=True)
        self.addCleanup(self.admin.close)
        self.admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(self.dbname)))
        self.addCleanup(lambda: self.admin.execute(
            sql.SQL('DROP DATABASE {}').format(sql.Identifier(self.dbname))))
        self.conn = psycopg.connect(self.dsn, autocommit=True)
        self.addCleanup(self.conn.close)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)


class MigrationTests(DisposableDatabaseCase):
    def folder(self, names=None):
        target = self.tmp / uuid.uuid4().hex
        target.mkdir()
        for path in sorted((ROOT / 'sql').glob('0*.sql')):
            if names is None or path.name in names:
                shutil.copyfile(path, target / path.name)
        return target

    def test_existing_v1_database_upgrades_without_losing_rows(self):
        v1 = self.folder({'001_warehouse.sql'})
        self.assertEqual(w.migrate(self.conn, v1), 'APPLIED')
        self.conn.execute("INSERT INTO sim.source(source_id) VALUES('synthetic_before_upgrade')")
        self.assertEqual(w.migrate(self.conn), 'APPLIED')
        self.assertEqual(w.migrate(self.conn), 'REUSED')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM sim.source').fetchone()[0], 1)
        self.assertIsNotNone(self.conn.execute("SELECT to_regclass('ml.prediction')").fetchone()[0])

    def test_line_endings_do_not_look_like_an_edited_migration(self):
        w.migrate(self.conn)
        crlf = self.folder()
        for path in crlf.iterdir():
            path.write_bytes(path.read_bytes().replace(b'\n', b'\r\n'))
        self.assertEqual(w.migrate(self.conn, crlf), 'REUSED')
        edited = self.folder()
        with (edited / '001_warehouse.sql').open('ab') as stream:
            stream.write(b'-- edited after release\n')
        with self.assertRaises(w.WarehouseError):
            w.migrate(self.conn, edited)

    def test_failed_migration_leaves_no_partial_history(self):
        broken = self.folder()
        (broken / '003_broken.sql').write_text('CREATE TABLE ml.half_done(id INT); SELECT * FROM missing_table;')
        with self.assertRaises(psycopg.errors.UndefinedTable):
            w.migrate(self.conn, broken)
        self.assertIsNone(self.conn.execute("SELECT to_regclass('ops.schema_migrations')").fetchone()[0])
        self.assertEqual(w.migrate(self.conn), 'APPLIED')

    def test_newer_database_and_numbering_gap_are_refused(self):
        w.migrate(self.conn)
        with self.assertRaises(w.WarehouseError):
            w.migrate(self.conn, self.folder({'001_warehouse.sql'}))
        with self.assertRaises(w.WarehouseError):
            w.discover_migrations(self.folder({'002_model_predictions.sql'}))


@unittest.skipUnless(ENABLED and (os.environ.get('REVIEWLENS_PG_BIN') or shutil.which('pg_dump')),
                     'PostgreSQL client tools are not installed')
class BackupDrillTests(DisposableDatabaseCase):
    def setUp(self):
        super().setUp()
        project = self.tmp / 'project'
        project.mkdir()
        fixture_project(project)
        run_ingestion(project)
        w.load_snapshot(project, conn=self.conn)
        w.ingest_batch(self.conn, 'synthetic_backup', 'b1', [
            {'event_id': 'e1', 'event_sequence': 1, 'source_review_id': 'r1', 'source_version': 1,
             'comment': 'Pin tốt 👌\nmàn đẹp', 'n_star': 5, 'operation': 'upsert'}])

    def restore_databases(self):
        return self.admin.execute("SELECT COUNT(*) FROM pg_database WHERE datname LIKE 'reviewlens_restore_%'").fetchone()[0]

    def test_drill_restores_every_table_and_removes_its_database(self):
        report = b.run_drill(self.dsn, self.tmp / 'backups')
        self.assertEqual(report['status'], 'PASSED', report)
        self.assertEqual(report['tables']['core.benchmark_review']['rows'], 3)
        self.assertEqual(report['tables']['sim.review_current']['rows'], 1)
        self.assertEqual(self.restore_databases(), 0)

    def test_write_during_the_dump_does_not_cause_a_false_mismatch(self):
        original = b.run_tool

        def write_first(name, dsn, arguments):
            if name == 'pg_dump':
                self.conn.execute("INSERT INTO sim.source(source_id) VALUES('synthetic_during_dump')")
            return original(name, dsn, arguments)

        with patch.object(b, 'run_tool', side_effect=write_first):
            report = b.run_drill(self.dsn, self.tmp / 'backups')
        self.assertEqual(report['status'], 'PASSED', report)
        self.assertEqual(report['tables']['sim.source']['rows'], 1)

    def test_truncated_dump_fails_and_cleans_up(self):
        path = self.tmp / 'full.dump'
        expected = b.dump(self.dsn, path)
        path.write_bytes(path.read_bytes()[:path.stat().st_size // 2])
        with self.assertRaises(w.WarehouseError):
            b.restore_and_compare(self.dsn, path, expected)
        self.assertEqual(self.restore_databases(), 0)

    def test_silent_content_change_is_detected(self):
        path = self.tmp / 'full.dump'
        expected = b.dump(self.dsn, path)
        expected['core.benchmark_review']['md5'] = '0' * 32
        with self.assertRaisesRegex(w.WarehouseError, 'core.benchmark_review'):
            b.restore_and_compare(self.dsn, path, expected)


if __name__ == '__main__':
    unittest.main()
