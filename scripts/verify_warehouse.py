"""Run real database integration tests and save credential-free evidence."""
import os
import sys
import time
import unittest
from datetime import datetime, timezone

from audit_dataset import ROOT, sha256, write_json


class SafeResult(unittest.TextTestResult):
    def _exc_info_to_string(self, err, test):
        # Driver tracebacks can include connection details; expose types only.
        return f'{err[0].__name__}: details suppressed; inspect the failing test locally.'


def main():
    os.environ['REVIEWLENS_TEST_POSTGRES'] = '1'
    started = time.monotonic()
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests/integration'), pattern='test_*.py')
    result = unittest.TextTestRunner(verbosity=2, resultclass=SafeResult).run(suite)
    passed = result.wasSuccessful() and result.testsRun > 0 and not result.skipped
    paths = ['scripts/warehouse_db.py', 'scripts/warehouse_quality.py', 'scripts/ingest_incremental.py',
             'scripts/run_de_pipeline.py', 'scripts/backup_restore.py', 'scripts/verify_warehouse.py', 'relens/ml/batch.py',
             *(p.relative_to(ROOT).as_posix() for folder in ['sql', 'tests/integration']
               for p in sorted((ROOT / folder).glob('*.*')) if p.suffix in {'.sql', '.py'})]
    report = {'status': 'PASSED' if passed else 'FAILED',
              'verified_at': datetime.now(timezone.utc).isoformat(),
              'duration_seconds': round(time.monotonic() - started, 3),
              'tests_run': result.testsRun, 'failures': len(result.failures),
              'errors': len(result.errors), 'skipped': len(result.skipped),
              'scope': 'Real PostgreSQL; disposable database; synthetic source fixtures',
              'code_sha256': {p: sha256((ROOT / p).read_bytes()) for p in paths}}
    write_json(ROOT / 'reports/warehouse_verification.json', report)
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
