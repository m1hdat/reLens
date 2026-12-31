"""Batch scoring against real PostgreSQL: idempotent, atomic, and equal to Python metrics."""
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

try:
    import sklearn  # noqa: F401
    ENABLED = os.environ.get('REVIEWLENS_TEST_POSTGRES') == '1'
except ImportError:
    ENABLED = False
if ENABLED:
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    import warehouse_db as w
    from relens.data import load_dataset
    from relens.ml.batch import store
    from relens.ml.registry import Registry
    from relens.ml.train import LADDER, train
    from relens.synthetic import create_project
    from run_pipeline import run_pipeline


@unittest.skipUnless(ENABLED, 'Needs PostgreSQL and requirements-ml.txt')
class PredictionStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = create_project(Path(temporary.name) / 'project', sizes=(300, 80, 80))
        run_pipeline(cls.root)
        train(cls.root, ladder=[LADDER[-1]], jobs=2, log=lambda *_: None)
        cls.dataset = load_dataset(cls.root)
        cls.model, cls.manifest = Registry(cls.root).load()
        cls.out = cls.model.predict(cls.dataset.splits['Test'].texts)
        base = os.environ.get('REVIEWLENS_DSN') or w.local_config().get('REVIEWLENS_DSN')
        cls.dbname = 'reviewlens_test_' + uuid.uuid4().hex
        cls.admin = psycopg.connect(base, autocommit=True)
        cls.addClassCleanup(cls.admin.close)
        cls.admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(cls.dbname)))
        cls.addClassCleanup(lambda: cls.admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(cls.dbname))))
        cls.conn = psycopg.connect(make_conninfo(base, dbname=cls.dbname), autocommit=True)
        cls.addClassCleanup(cls.conn.close)
        w.migrate(cls.conn)

    def setUp(self):
        self.conn.execute('TRUNCATE core.dataset_snapshot CASCADE')
        w.load_snapshot(self.root, conn=self.conn)

    def save(self, out=None, **kwargs):
        return store(self.conn, self.manifest, self.dataset, 'Test', out or self.out, **kwargs)

    def count(self):
        return self.conn.execute('SELECT COUNT(*) FROM ml.prediction').fetchone()[0]

    def test_rerun_verifies_and_adds_nothing(self):
        self.assertEqual(self.save()['action'], 'CREATED')
        self.assertEqual(self.save()['action'], 'REUSED')
        self.assertEqual(self.count(), 80 * 11)

    def test_failure_leaves_no_model_run_or_prediction(self):
        with self.assertRaises(w.WarehouseError):
            self.save(fail_before_commit=True)
        for table in ['ml.model_version', 'ml.prediction_run', 'ml.prediction']:
            self.assertEqual(self.conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)

    def test_changed_predictions_and_tampered_rows_are_refused(self):
        self.save()
        changed = {**self.out, 'probability': self.out['probability'] * 0.5}
        with self.assertRaises(w.WarehouseError):
            self.save(changed)
        self.conn.execute("UPDATE ml.prediction SET probability=0.123456 WHERE aspect='BATTERY'")
        with self.assertRaises(w.WarehouseError):
            self.save()

    def test_predictions_need_a_loaded_snapshot(self):
        self.conn.execute('TRUNCATE core.dataset_snapshot CASCADE')
        with self.assertRaisesRegex(w.WarehouseError, 'run_de_pipeline'):
            self.save()

    def test_database_rejects_sentiment_without_presence(self):
        self.save()
        for statement in ["UPDATE ml.prediction SET sentiment='Positive' WHERE NOT present",
                          "UPDATE ml.prediction SET sentiment=NULL WHERE present AND aspect<>'OTHERS'"]:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.conn.execute(statement)


if __name__ == '__main__':
    unittest.main()
