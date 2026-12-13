"""Run file pipeline, PostgreSQL load and SQL reconciliation with explicit lineage."""
import argparse
import json
import time
import uuid
from datetime import datetime, timezone

from audit_dataset import ROOT, write_json
from run_pipeline import run_pipeline
from warehouse_db import connect, load_snapshot
from warehouse_quality import check_warehouse


def run_de(root=ROOT, fail_on_warn=False, recover_stale=False):
    now = datetime.now(timezone.utc)
    run_id = now.strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:12]
    record = {'run_id': run_id, 'started_at': now.isoformat(), 'status': 'RUNNING', 'stages': []}
    started = time.monotonic()

    def stage(name, operation):
        item = {'name': name, 'status': 'RUNNING'}
        record['stages'].append(item)
        tick = time.monotonic()
        try:
            item['result'] = operation()
            item['status'] = 'SUCCEEDED'
            return item['result']
        except Exception as exc:
            item.update(status='FAILED', error_class=type(exc).__name__, sqlstate=getattr(exc, 'sqlstate', None))
            raise
        finally:
            item['duration_ms'] = round(1000 * (time.monotonic() - tick), 3)

    try:
        files = stage('file_pipeline', lambda: run_pipeline(root, fail_on_warn=fail_on_warn, recover_stale=recover_stale))
        # Keep only non-sensitive lineage, not an embedded copy of arbitrary upstream errors.
        record['stages'][0]['result'] = {'run_id': files['run_id'], 'status': files['status'], 'outputs': files['outputs']}
        if files['status'] not in {'SUCCESS', 'SUCCESS_WITH_WARNINGS'}:
            record['stages'][0]['status'] = 'FAILED'
            raise ValueError('File pipeline did not publish a complete build')
        build_id = files['outputs']['ingestion_build_id']
        record['ingestion_build_id'] = build_id
        with connect(root=root) as conn:
            stage('warehouse_load', lambda: load_snapshot(root, build_id, conn=conn))
            stage('warehouse_quality', lambda: check_warehouse(conn, root, build_id))
        record['status'] = files['status']
    except Exception as exc:
        record.update(status='FAILED', error_class=type(exc).__name__, sqlstate=getattr(exc, 'sqlstate', None))
    for name in ['file_pipeline', 'warehouse_load', 'warehouse_quality']:
        if not any(s['name'] == name for s in record['stages']):
            record['stages'].append({'name': name, 'status': 'SKIPPED'})
    record.update(finished_at=datetime.now(timezone.utc).isoformat(), duration_ms=round(1000 * (time.monotonic() - started), 3))
    write_json(root / 'reports/de_runs' / run_id / 'run.json', record)
    write_json(root / 'reports/de_latest.json', record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fail-on-warn', action='store_true')
    parser.add_argument('--recover-stale', action='store_true')
    args = parser.parse_args()
    result = run_de(fail_on_warn=args.fail_on_warn, recover_stale=args.recover_stale)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] in {'SUCCESS', 'SUCCESS_WITH_WARNINGS'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
