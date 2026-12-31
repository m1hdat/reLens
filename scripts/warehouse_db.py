"""PostgreSQL warehouse and isolated synthetic incremental ingestion.

Never prints a DSN/password. Use parameterized SQL and explicit transactions.
"""
import argparse
import json
import os
import re
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from audit_dataset import ROOT, sha256, write_json
from build_serving import load_ingestion
from ingest_dataset import json_bytes


class WarehouseError(ValueError):
    pass


def local_config(root=ROOT):
    path = Path(root) / '.env.local'
    values = {}
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                values[key] = value
    return values


def connect(dsn=None, root=ROOT):
    value = dsn or os.environ.get('REVIEWLENS_DSN') or local_config(root).get('REVIEWLENS_DSN')
    if not value:
        raise WarehouseError('Chưa có REVIEWLENS_DSN hoặc .env.local; xem docs/WAREHOUSE.md.')
    return psycopg.connect(value, autocommit=True, connect_timeout=8)


def migration_checksum(raw):
    """Hash the SQL text, not the checkout: Git may give the same file CRLF on Windows."""
    return sha256(raw.replace(b'\r\n', b'\n'))


def discover_migrations(folder=ROOT / 'sql'):
    """Numbered files in order; the sequence must start at 1 and have no gap or duplicate."""
    found = sorted((int(p.name[:3]), p) for p in Path(folder).glob('[0-9][0-9][0-9]_*.sql'))
    if not found or [version for version, _ in found] != list(range(1, len(found) + 1)):
        raise WarehouseError('Migration phải đánh số liên tục từ 001, không trùng.')
    return found


def migrate(conn, folder=ROOT / 'sql'):
    """Apply pending migrations in one transaction; refuse edited or unknown history."""
    migrations = discover_migrations(folder)
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(71017001)')
        conn.execute('CREATE SCHEMA IF NOT EXISTS ops')
        conn.execute('CREATE TABLE IF NOT EXISTS ops.schema_migrations (version INTEGER PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)')
        applied = dict(conn.execute('SELECT version,checksum FROM ops.schema_migrations').fetchall())
        if set(applied) - {version for version, _ in migrations}:
            raise WarehouseError('Database có migration mới hơn code này; hãy cập nhật code.')
        pending = 0
        for version, path in migrations:
            raw = path.read_bytes()
            checksum = migration_checksum(raw)
            if version in applied:
                if applied[version] != checksum:
                    raise WarehouseError(f'Migration {version:03d} đã đổi checksum; phải tạo migration mới, không ghi đè lịch sử.')
                continue
            conn.execute(raw.decode('utf-8'), prepare=False)
            conn.execute('INSERT INTO ops.schema_migrations(version,checksum) VALUES(%s,%s)', (version, checksum))
            pending += 1
    return 'APPLIED' if pending else 'REUSED'


def verify_snapshot(conn, snapshot_id, reviews, labels):
    actual = conn.execute('''SELECT review_id,snapshot_id,split,source_index,source_record_number,
        source_file,source_file_sha256,comment,content_sha256,n_star,date_time_raw,label_raw
        FROM core.benchmark_review WHERE snapshot_id=%s''', (snapshot_id,)).fetchall()
    expected = {(r['review_id'], r['source_snapshot_id'], r['split'], r['source_index'], r['source_record_number'],
                 r['source_file'], r['source_file_sha256'], r['comment'], r['content_sha256'], r['n_star'],
                 r['date_time_raw'], r['label_raw']) for r in reviews}
    if len(actual) != len(expected) or set(actual) != expected:
        raise WarehouseError('Các review SQL không khớp toàn bộ bản ghi nguồn đã kiểm chứng.')
    actual_labels = conn.execute('''SELECT l.review_id,l.aspect,l.sentiment,l.label_position
        FROM core.benchmark_label l JOIN core.benchmark_review r USING(review_id)
        WHERE r.snapshot_id=%s''', (snapshot_id,)).fetchall()
    expected_labels = {(l['review_id'], l['aspect'], l['sentiment'], l['label_position']) for l in labels}
    if len(actual_labels) != len(expected_labels) or set(actual_labels) != expected_labels:
        raise WarehouseError('Các nhãn SQL không khớp nguồn đã kiểm chứng.')


def load_snapshot(root=ROOT, ingestion_build=None, conn=None, fail_after_reviews=False):
    root = Path(root)
    reviews, labels, manifest, manifest_hash, audit = load_ingestion(root, ingestion_build)
    own = conn is None
    conn = conn or connect(root=root)
    try:
        migrate(conn)
        sid = manifest['recipe']['source_snapshot_id']
        representation = sha256(json_bytes({name: manifest['files'][name]['sha256'] for name in ['reviews.jsonl', 'review_labels.jsonl']}))
        with conn.transaction():
            conn.execute('SELECT pg_advisory_xact_lock(71017002)')
            existing = conn.execute('SELECT representation_sha256 FROM core.dataset_snapshot WHERE snapshot_id=%s', (sid,)).fetchone()
            if existing and existing[0] != representation:
                raise WarehouseError('Cùng snapshot nhưng representation khác; không tự ghi đè warehouse.')
            action = 'REUSED_SNAPSHOT' if existing else 'CREATED'
            if not existing:
                conn.execute('INSERT INTO core.dataset_snapshot VALUES(%s,%s,%s,%s,CURRENT_TIMESTAMP)', (sid, representation, len(reviews), len(labels)))
                with conn.cursor().copy('''COPY core.benchmark_review
                    (review_id,snapshot_id,split,source_index,source_record_number,source_file,source_file_sha256,
                     comment,content_sha256,n_star,date_time_raw,label_raw) FROM STDIN''') as copy:
                    for r in reviews:
                        copy.write_row((r['review_id'], sid, r['split'], r['source_index'], r['source_record_number'],
                                        r['source_file'], r['source_file_sha256'], r['comment'], r['content_sha256'],
                                        r['n_star'], r['date_time_raw'], r['label_raw']))
                if fail_after_reviews:
                    raise WarehouseError('Simulated failure after review COPY, before labels.')
                with conn.cursor().copy('COPY core.benchmark_label(review_id,aspect,sentiment,label_position) FROM STDIN') as copy:
                    for label in labels:
                        copy.write_row((label['review_id'], label['aspect'], label['sentiment'], label['label_position']))
            verify_snapshot(conn, sid, reviews, labels)
            row = conn.execute('SELECT ingestion_manifest_sha256 FROM ops.snapshot_load WHERE ingestion_build_id=%s', (manifest['build_id'],)).fetchone()
            if row and row[0] != manifest_hash:
                raise WarehouseError('Cùng ingestion build ID nhưng manifest SQL khác.')
            conn.execute('''INSERT INTO ops.snapshot_load(ingestion_build_id,snapshot_id,ingestion_manifest_sha256)
                          VALUES(%s,%s,%s) ON CONFLICT(ingestion_build_id) DO NOTHING''', (manifest['build_id'], sid, manifest_hash))
        return {'status': 'SUCCESS', 'action': action, 'snapshot_id': sid, 'ingestion_build_id': manifest['build_id'],
                'reviews': len(reviews), 'labels': len(labels), 'full_row_verification': True,
                'source_audit_report_id': audit['report_id'], 'representation_sha256': representation}
    finally:
        if own:
            conn.close()


def validate_event(event):
    required = {'event_id','event_sequence','source_review_id','source_version','comment','n_star','operation'}
    if not isinstance(event, dict) or set(event) != required:
        return 'event_schema'
    for key in ['event_id', 'source_review_id']:
        if not isinstance(event[key], str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', event[key]):
            return 'invalid_identity'
    if type(event['event_sequence']) is not int or event['event_sequence'] <= 0:
        return 'invalid_event_sequence'
    if type(event['source_version']) is not int or event['source_version'] <= 0:
        return 'invalid_source_version'
    if type(event['n_star']) is not int or not 1 <= event['n_star'] <= 5:
        return 'invalid_rating'
    if not isinstance(event['comment'], str) or not event['comment'].strip():
        return 'empty_comment'
    if not isinstance(event['operation'], str) or event['operation'] not in {'upsert', 'delete'}:
        return 'invalid_operation'
    return None


def ingest_batch(conn, source_id, batch_id, events, fail_after_events=None):
    """Atomic batch. A newer source version wins; event-time filtering is not used."""
    if not re.fullmatch(r'synthetic_[A-Za-z0-9_.-]{1,80}', source_id):
        raise WarehouseError('Incremental demo requires an explicitly synthetic_ source ID.')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', batch_id) or not isinstance(events, list):
        raise WarehouseError('Invalid batch ID or payload.')
    payload_hash = sha256(json_bytes(events))
    result = {'source_id': source_id, 'batch_id': batch_id, 'synthetic': True, 'source_records': len(events),
              'inserted': 0, 'updated': 0, 'stale': 0, 'unchanged': 0, 'duplicate_events': 0, 'quarantined': 0}
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(71017,hashtext(%s))', (source_id,))
        conn.execute('INSERT INTO sim.source(source_id) VALUES(%s) ON CONFLICT DO NOTHING', (source_id,))
        previous = conn.execute('SELECT payload_sha256,result FROM sim.batch WHERE source_id=%s AND batch_id=%s', (source_id,batch_id)).fetchone()
        if previous:
            if previous[0] != payload_hash:
                raise WarehouseError('Batch ID reused with different bytes; transaction rejected.')
            return {**previous[1], 'action': 'REUSED'}
        max_sequence = None
        for number, event in enumerate(events, start=1):
            reason = validate_event(event)
            if reason:
                conn.execute('INSERT INTO sim.quarantine VALUES(%s,%s,%s,%s,%s)', (source_id,batch_id,number,reason,Jsonb(event)))
                result['quarantined'] += 1
                continue
            event_hash = sha256(json_bytes(event))
            prior = conn.execute('''SELECT event_id,payload_sha256 FROM sim.event_ledger
                WHERE source_id=%s AND (event_id=%s OR event_sequence=%s)''', (source_id,event['event_id'],event['event_sequence'])).fetchall()
            if prior:
                if len(prior) != 1 or prior[0] != (event['event_id'], event_hash):
                    raise WarehouseError('Event identity/sequence collision with different payload; batch rejected.')
                result['duplicate_events'] += 1
                continue
            value = {k: event[k] for k in ['source_review_id','source_version','comment','n_star','operation']}
            version_hash = sha256(json_bytes(value))
            old_version = conn.execute('''SELECT payload_sha256 FROM sim.review_history
                WHERE source_id=%s AND source_review_id=%s AND source_version=%s''', (source_id,event['source_review_id'],event['source_version'])).fetchone()
            if old_version and old_version[0] != version_hash:
                conn.execute('INSERT INTO sim.quarantine VALUES(%s,%s,%s,%s,%s)', (source_id,batch_id,number,'conflicting_source_version',Jsonb(event)))
                result['quarantined'] += 1
                continue
            conn.execute('''INSERT INTO sim.review_history VALUES(%s,%s,%s,%s,%s)
                ON CONFLICT(source_id,source_review_id,source_version) DO NOTHING''',
                         (source_id,event['source_review_id'],event['source_version'],version_hash,Jsonb(value)))
            current = conn.execute('SELECT source_version FROM sim.review_current WHERE source_id=%s AND source_review_id=%s', (source_id,event['source_review_id'])).fetchone()
            disposition = 'inserted' if not current else 'updated' if event['source_version'] > current[0] else 'stale' if event['source_version'] < current[0] else 'unchanged'
            if disposition in {'inserted','updated'}:
                conn.execute('''INSERT INTO sim.review_current(source_id,source_review_id,source_version,comment,n_star,is_deleted,payload_sha256,last_event_id)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(source_id,source_review_id) DO UPDATE SET
                      source_version=EXCLUDED.source_version,comment=EXCLUDED.comment,n_star=EXCLUDED.n_star,
                      is_deleted=EXCLUDED.is_deleted,payload_sha256=EXCLUDED.payload_sha256,
                      last_event_id=EXCLUDED.last_event_id,changed_at=CURRENT_TIMESTAMP
                    WHERE EXCLUDED.source_version>sim.review_current.source_version''',
                             (source_id,event['source_review_id'],event['source_version'],event['comment'],event['n_star'],event['operation']=='delete',version_hash,event['event_id']))
            conn.execute('INSERT INTO sim.event_ledger VALUES(%s,%s,%s,%s,%s,%s)', (source_id,event['event_id'],event['event_sequence'],event_hash,Jsonb(event),disposition))
            result[disposition] += 1
            max_sequence = max(max_sequence or 0, event['event_sequence'])
            if fail_after_events is not None and number >= fail_after_events:
                raise WarehouseError('Simulated failure inside batch transaction.')
        if sum(result[k] for k in ['inserted','updated','stale','unchanged','duplicate_events','quarantined']) != len(events):
            raise WarehouseError('Batch accounting failed.')
        if max_sequence is not None:
            conn.execute('''INSERT INTO sim.watermark(source_id,max_committed_event_sequence) VALUES(%s,%s)
                ON CONFLICT(source_id) DO UPDATE SET max_committed_event_sequence=GREATEST(sim.watermark.max_committed_event_sequence,EXCLUDED.max_committed_event_sequence),changed_at=CURRENT_TIMESTAMP''', (source_id,max_sequence))
        conn.execute('INSERT INTO sim.batch(source_id,batch_id,payload_sha256,source_records,result) VALUES(%s,%s,%s,%s,%s)', (source_id,batch_id,payload_hash,len(events),Jsonb(result)))
    return {**result, 'action': 'COMMITTED'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ingestion-build')
    args = parser.parse_args()
    try:
        result = load_snapshot(ingestion_build=args.ingestion_build)
    except (psycopg.Error, ValueError, OSError) as exc:
        result = {'status': 'FAILED', 'error_class': type(exc).__name__, 'sqlstate': getattr(exc,'sqlstate',None)}
        write_json(ROOT / 'reports/warehouse_latest.json', result)
        print('Warehouse load failed:', result['error_class'], result['sqlstate'] or '')
        return 1
    write_json(ROOT / 'reports/warehouse_latest.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    if hasattr(__import__('sys').stdout, 'reconfigure'):
        __import__('sys').stdout.reconfigure(encoding='utf-8')
    __import__('sys').exit(main())
