"""One-command local Spark -> Parquet -> SQL Server pipeline; never an ADF emulator."""
import argparse
import json
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from audit_dataset import ROOT, write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', default=str(ROOT / 'examples/azure/input'))
    parser.add_argument('--output-root', default=str(ROOT / 'tmp/azure/builds'))
    parser.add_argument('--database', default='reviewlens_azure')
    parser.add_argument('--report', default=str(ROOT / 'tmp/azure/local_run.json'))
    args = parser.parse_args()
    started = time.monotonic()
    spark = None
    report = {'status': 'FAILED', 'scope': 'Local PySpark and real SQL Server; no Azure execution',
              'started_at': datetime.now(timezone.utc).isoformat(),
              'run_id': datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:12],
              'stage': 'spark_start'}
    try:
        from pyspark.sql import SparkSession
        from spark_training import run_transform, read_artifact
        from sqlserver_warehouse import create_database, connect, migrate, load
        spark = (SparkSession.builder.master('local[2]').appName('reviewlens-azure-local')
                 .config('spark.sql.shuffle.partitions', '2').config('spark.ui.enabled', 'false')
                 .getOrCreate())
        spark.sparkContext.setLogLevel('ERROR')
        report['spark_version'] = spark.version
        report['stage'] = 'transform'
        report['transform'] = run_transform(spark, args.input, args.output_root)
        report['lineage'] = read_artifact(Path(report['transform']['output_directory']))[2]['lineage']
        report['stage'] = 'sqlserver_setup'
        create_database(args.database)
        with connect(args.database) as conn:
            migrate(conn)
            report['stage'] = 'sqlserver_load'
            cursor = conn.cursor()
            cursor.execute("SELECT CAST(SERVERPROPERTY('ProductVersion') AS VARCHAR(40))")
            report['sqlserver_version'] = cursor.fetchone()[0]
            conn.rollback()
            report['sqlserver'] = load(conn, Path(report['transform']['output_directory']))
        report['status'] = 'PASSED'
        report['stage'] = 'complete'
    except Exception as exc:
        # Database/driver exceptions can contain connection details; keep reports safe.
        report['error_class'] = type(exc).__name__
        report['error_frames'] = [{'file': Path(frame.filename).name, 'line': frame.lineno,
                                   'function': frame.name}
                                  for frame in traceback.extract_tb(exc.__traceback__)]
    finally:
        if spark is not None:
            spark.stop()
        report['duration_seconds'] = round(time.monotonic() - started, 3)
        write_json(ROOT / 'tmp/azure/runs' / (report['run_id'] + '.json'), report)
        write_json(Path(args.report), report)
    print(json.dumps(report, indent=2))
    return 0 if report['status'] == 'PASSED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
