"""Real Spark and SQL Server checks against a disposable, randomly named database."""
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
ENABLED = os.environ.get('REVIEWLENS_TEST_AZURE') == '1'


@unittest.skipUnless(ENABLED, 'Run scripts/verify_azure_local.py inside the Azure-local runner.')
class AzureStackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pyspark.sql import SparkSession
        import sqlserver_warehouse as db
        from spark_training import run_transform
        cls.db = db
        cls.spark = (SparkSession.builder.master('local[2]').appName('reviewlens-azure-tests')
                     .config('spark.sql.shuffle.partitions', '2').config('spark.ui.enabled', 'false')
                     .getOrCreate())
        cls.addClassCleanup(cls.spark.stop)
        cls.spark.sparkContext.setLogLevel('ERROR')
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.base = Path(cls.temporary.name)
        cls.result = run_transform(cls.spark, ROOT / 'examples/azure/input', cls.base / 'builds')
        cls.artifact = Path(cls.result['output_directory'])
        cls.dbname = 'reviewlens_azure_test_' + uuid.uuid4().hex
        db.create_database(cls.dbname)
        cls.addClassCleanup(cls.drop_database)
        with db.connect(cls.dbname) as conn:
            db.migrate(conn)

    @classmethod
    def drop_database(cls):
        import re
        if not re.fullmatch(r'reviewlens_azure_test_[0-9a-f]{32}', cls.dbname):
            raise RuntimeError('Refusing to drop a non-test database.')
        with cls.db.connect() as conn:
            conn.autocommit(True)
            conn.cursor().execute('DROP DATABASE [' + cls.dbname + ']')

    def setUp(self):
        self.conn = self.db.connect(self.dbname)
        self.addCleanup(self.conn.close)
        cursor = self.conn.cursor()
        cursor.execute('DELETE FROM rl.label; DELETE FROM rl.review; DELETE FROM rl.build;')
        self.conn.commit()

    def test_parquet_matches_python_and_rerun_reuses_build(self):
        from spark_training import run_transform
        repeated = run_transform(self.spark, ROOT / 'examples/azure/input', self.base / 'builds')
        self.assertEqual(repeated['action'], 'REUSED')
        self.assertEqual(repeated['build_id'], self.result['build_id'])

    def test_test_changes_do_not_change_train_or_leak_features(self):
        from azure_contract import read_bundle
        from spark_training import training_frames, assert_same
        from pyspark.sql import functions as F
        reviews, labels, _, _ = read_bundle(ROOT / 'examples/azure/input')
        before = training_frames(self.spark, reviews, labels)
        changed, altered = deepcopy(reviews), deepcopy(labels)
        test_ids = {r['review_id'] for r in reviews if r['split'] == 'Test'}
        for r in changed:
            if r['review_id'] in test_ids:
                r['comment'] = 'TEST_ONLY_SENTINEL'
        for l in altered:
            if l['review_id'] in test_ids and l['aspect'] != 'OTHERS':
                l['sentiment'] = 'Neutral'
        after = training_frames(self.spark, changed, altered)
        self.assertEqual(before[0].columns, ['review_id', 'split', 'comment'])
        for left, right in zip(before, after):
            select_train = lambda frame: [r.asDict(recursive=True) for r in frame.where(F.col('split') == 'Train').collect()]
            assert_same(select_train(left), select_train(right))

    def test_sql_rollback_then_load_and_replay(self):
        with self.assertRaises(RuntimeError):
            self.db.load(self.conn, self.artifact, fail_after_reviews=True)
        cursor = self.conn.cursor()
        for table in ['build', 'review', 'label']:
            cursor.execute('SELECT COUNT(*) FROM rl.' + table)
            self.assertEqual(cursor.fetchone()[0], 0)
        self.conn.rollback()
        self.assertEqual(self.db.load(self.conn, self.artifact)['action'], 'CREATED')
        self.assertEqual(self.db.load(self.conn, self.artifact)['action'], 'REUSED')

    def test_sql_corruption_is_detected_on_reuse(self):
        self.db.load(self.conn, self.artifact)
        self.conn.cursor().execute("UPDATE rl.review SET comment=N'corrupted' WHERE split='Train'")
        self.conn.commit()
        with self.assertRaisesRegex(ValueError, 'full-row'):
            self.db.load(self.conn, self.artifact)

    def test_sql_constraints_reject_sentiment_for_others(self):
        import pymssql
        self.db.load(self.conn, self.artifact)
        with self.assertRaises(pymssql.IntegrityError):
            self.conn.cursor().execute("UPDATE rl.label SET sentiment='Neutral' WHERE aspect='OTHERS'")
        self.conn.rollback()

    def test_sql_migration_drift_is_rejected(self):
        from audit_dataset import sha256
        self.conn.cursor().execute('UPDATE rl.schema_migration SET checksum=%s WHERE version=1', ('0' * 64,))
        self.conn.commit()
        try:
            with self.assertRaisesRegex(ValueError, 'checksum drift'):
                self.db.migrate(self.conn)
        finally:
            original = sha256((ROOT / 'sql/azure_sqlserver.sql').read_bytes())
            self.conn.cursor().execute('UPDATE rl.schema_migration SET checksum=%s WHERE version=1', (original,))
            self.conn.commit()

    def test_concurrent_same_build_has_one_writer(self):
        def write():
            with self.db.connect(self.dbname) as conn:
                return self.db.load(conn, self.artifact)['action']
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: write(), range(2)))
        self.assertCountEqual(results, ['CREATED', 'REUSED'])

    def test_corrupt_artifact_is_rejected_before_load(self):
        from spark_training import read_artifact
        destination = self.base / 'corrupt-copy'
        shutil.copytree(self.artifact, destination)
        with (destination / 'reviews.jsonl').open('ab') as stream:
            stream.write(b'\n')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            read_artifact(destination)
