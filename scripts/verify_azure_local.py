"""Execute real local Spark/SQL Server tests and write secret-free evidence."""
import json
import os
import time
import unittest
from datetime import datetime, timezone

from audit_dataset import ROOT, sha256, write_json


class SafeResult(unittest.TextTestResult):
    def _exc_info_to_string(self, err, test):
        if issubclass(err[0], AssertionError):
            return super()._exc_info_to_string(err, test)
        return f'{err[0].__name__}: details suppressed to protect connection information.'


def main():
    os.environ['REVIEWLENS_TEST_AZURE'] = '1'
    started = time.monotonic()
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests/azure'))
    result = unittest.TextTestRunner(verbosity=2, resultclass=SafeResult).run(suite)
    passed = result.wasSuccessful() and result.testsRun > 0 and not result.skipped
    files = ['scripts/azure_contract.py', 'scripts/spark_training.py', 'scripts/sqlserver_warehouse.py',
             'sql/azure_sqlserver.sql', 'tests/azure/test_azure_stack.py']
    report = {'status': 'PASSED' if passed else 'FAILED', 'tests_run': result.testsRun,
              'failures': len(result.failures), 'errors': len(result.errors), 'skipped': len(result.skipped),
              'verified_at': datetime.now(timezone.utc).isoformat(),
              'duration_seconds': round(time.monotonic() - started, 3),
              'scope': 'Real local PySpark and SQL Server; synthetic fixtures; disposable database',
              'azure_execution': False, 'adf_execution': False,
              'code_sha256': {name: sha256((ROOT / name).read_bytes()) for name in files}}
    write_json(ROOT / 'tmp/azure/verification.json', report)
    print(json.dumps(report, indent=2))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
