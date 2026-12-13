"""Load one explicitly synthetic JSON batch atomically; exit 2 means quarantine."""
import argparse
import json
from pathlib import Path
import psycopg
from audit_dataset import ROOT, write_json
from warehouse_db import connect, migrate, ingest_batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--batch-id', required=True)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--report', type=Path, default=ROOT / 'reports/incremental_latest.json')
    args = parser.parse_args()
    try:
        events = json.loads(args.input.read_text(encoding='utf-8'))
        with connect() as conn:
            migrate(conn)
            result = ingest_batch(conn, args.source, args.batch_id, events)
        result['status'] = 'COMMITTED_WITH_QUARANTINE' if result['quarantined'] else 'SUCCESS'
    except (psycopg.Error, ValueError, OSError) as exc:
        result = {'status': 'FAILED', 'error_class': type(exc).__name__, 'sqlstate': getattr(exc, 'sqlstate', None)}
    write_json(args.report, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result['status'] == 'FAILED' else 2 if result['quarantined'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
