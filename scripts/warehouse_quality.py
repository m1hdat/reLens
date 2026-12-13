"""Read-only reconciliation of one immutable ingestion build against PostgreSQL."""
import argparse
import json
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP

import psycopg
from audit_dataset import ROOT, write_json
from build_serving import load_ingestion
from warehouse_db import connect, verify_snapshot, WarehouseError


def check_warehouse(conn, root=ROOT, ingestion_build=None):
    reviews, labels, manifest, manifest_hash, audit = load_ingestion(root, ingestion_build)
    sid = manifest['recipe']['source_snapshot_id']
    # One MVCC snapshot prevents counts and row checks observing different commits.
    with conn.transaction():
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        verify_snapshot(conn, sid, reviews, labels)
        row = conn.execute('SELECT review_count,label_count FROM core.dataset_snapshot WHERE snapshot_id=%s', (sid,)).fetchone()
        if row != (len(reviews), len(labels)):
            raise WarehouseError('Registered snapshot counts differ from source.')
        lineage = conn.execute('SELECT snapshot_id,ingestion_manifest_sha256 FROM ops.snapshot_load WHERE ingestion_build_id=%s',
                               (manifest['build_id'],)).fetchone()
        if lineage != (sid, manifest_hash):
            raise WarehouseError('Warehouse load lineage differs from ingestion manifest.')
        splits = {r['review_id']: r['split'] for r in reviews}
        expected = Counter((splits[l['review_id']], l['aspect'], l['sentiment']) for l in labels)
        actual = {(s, a, sentiment): n for s, a, sentiment, n in conn.execute(
            'SELECT split,aspect,sentiment,annotation_count FROM mart.aspect_sentiment_counts WHERE snapshot_id=%s', (sid,))}
        if actual != dict(expected):
            raise WarehouseError('SQL annotation mart differs from source.')
        support = Counter((splits[l['review_id']], l['aspect']) for l in labels)
        denominators = Counter(r['split'] for r in reviews)
        expected_support = {(s, a, n, denominators[s],
                             (Decimal(100) * n / denominators[s]).quantize(Decimal('.000001'), rounding=ROUND_HALF_UP))
                            for (s, a), n in support.items()}
        actual_support = set(conn.execute('SELECT split,aspect,support,total_reviews,review_percentage FROM mart.aspect_support WHERE snapshot_id=%s', (sid,)))
        if actual_support != expected_support:
            raise WarehouseError('SQL support mart differs from source or uses the wrong denominator.')
        evidence = conn.execute('SELECT COUNT(*) FROM mart.review_evidence WHERE snapshot_id=%s', (sid,)).fetchone()[0]
        if evidence != len(labels):
            raise WarehouseError('Evidence mart count differs from source.')
    return {'status': 'PASSED', 'snapshot_id': sid, 'ingestion_build_id': manifest['build_id'],
            'reviews': len(reviews), 'annotations': len(labels), 'aggregate_groups': len(actual),
            'full_row_verification': True, 'mart_reconciliation': True,
            'source_audit_status': audit['summary']['status']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ingestion-build')
    args = parser.parse_args()
    try:
        with connect() as conn:
            result = check_warehouse(conn, ingestion_build=args.ingestion_build)
    except (psycopg.Error, ValueError, OSError) as exc:
        result = {'status': 'FAILED', 'error_class': type(exc).__name__, 'sqlstate': getattr(exc, 'sqlstate', None)}
    write_json(ROOT / 'reports/warehouse_quality_latest.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] == 'PASSED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
