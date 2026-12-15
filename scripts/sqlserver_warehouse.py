"""Transactional SQL Server snapshot loading; bounded driver-side load for this corpus."""
import os
import re
from collections import Counter

from audit_dataset import ROOT, sha256
from spark_training import read_artifact


def connect(database='master', **overrides):
    import pymssql
    options = dict(server=os.environ.get('REVIEWLENS_SQLSERVER_HOST', 'localhost'),
                   port=int(os.environ.get('REVIEWLENS_SQLSERVER_PORT', '11433')),
                   user=os.environ.get('REVIEWLENS_SQLSERVER_USER', 'sa'),
                   password=os.environ.get('REVIEWLENS_SQLSERVER_PASSWORD'),
                   database=database, charset='UTF-8', login_timeout=10, timeout=60,
                   encryption='require')
    options.update(overrides)
    if not options['password']:
        raise ValueError('SQL Server password is required through configuration or a secret scope.')
    return pymssql.connect(**options)


def create_database(name):
    if not re.fullmatch(r'reviewlens_azure(?:_test_[0-9a-f]{32})?', name):
        raise ValueError('Only the dedicated Azure-local database namespace is supported.')
    with connect() as conn:
        conn.autocommit(True)
        cursor = conn.cursor()
        cursor.execute('SELECT DB_ID(%s)', (name,))
        if cursor.fetchone()[0] is None:
            cursor.execute('CREATE DATABASE [' + name + ']')


def migrate(conn):
    cursor = conn.cursor()
    raw = (ROOT / 'sql/azure_sqlserver.sql').read_bytes()
    checksum = sha256(raw)
    try:
        cursor.execute('''DECLARE @r INT;
            EXEC @r=sys.sp_getapplock @Resource='reviewlens:schema',@LockMode='Exclusive',
                @LockOwner='Transaction',@LockTimeout=30000;
            IF @r < 0 THROW 51000, 'Schema lock acquisition failed', 1;''')
        cursor.execute("IF SCHEMA_ID(N'rl') IS NULL EXEC(N'CREATE SCHEMA rl')")
        cursor.execute('''IF OBJECT_ID(N'rl.schema_migration', N'U') IS NULL
            CREATE TABLE rl.schema_migration(version INT PRIMARY KEY, checksum CHAR(64) NOT NULL)''')
        cursor.execute('SELECT checksum FROM rl.schema_migration WHERE version=1')
        previous = cursor.fetchone()
        if previous:
            if previous[0] != checksum:
                raise ValueError('SQL Server migration checksum drift; do not rewrite applied migrations.')
        else:
            for batch in re.split(r'^GO\s*$', raw.decode('utf-8'), flags=re.M):
                if batch.strip():
                    cursor.execute(batch)
            cursor.execute('INSERT INTO rl.schema_migration VALUES(1,%s)', (checksum,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def verify(conn, build_id, reviews, labels):
    cursor = conn.cursor()
    cursor.execute('SELECT review_id,split,comment FROM rl.review WHERE build_id=%s', (build_id,))
    expected = Counter((r['review_id'], r['split'], r['comment']) for r in reviews)
    if Counter(cursor.fetchall()) != expected:
        raise ValueError('SQL Server full-row review reconciliation failed.')
    cursor.execute('SELECT review_id,aspect,sentiment,label_position FROM rl.label WHERE build_id=%s', (build_id,))
    expected_labels = Counter((l['review_id'], l['aspect'], l['sentiment'], l['label_position']) for l in labels)
    if Counter(cursor.fetchall()) != expected_labels:
        raise ValueError('SQL Server full-row label reconciliation failed.')
    splits = {r['review_id']: r['split'] for r in reviews}
    expected_counts = Counter((splits[l['review_id']], l['aspect'], l['sentiment']) for l in labels)
    cursor.execute('SELECT split,aspect,sentiment,annotation_count FROM rl.aspect_counts WHERE build_id=%s', (build_id,))
    if {(s, a, sentiment): n for s, a, sentiment, n in cursor.fetchall()} != dict(expected_counts):
        raise ValueError('SQL Server analytics mart reconciliation failed.')


def load(conn, artifact, fail_after_reviews=False):
    from pathlib import Path
    artifact = Path(artifact)
    reviews, labels, manifest = read_artifact(artifact)
    build_id = manifest['build_id']
    digest = sha256((artifact / 'manifest.json').read_bytes())
    cursor = conn.cursor()
    try:
        cursor.execute('SET XACT_ABORT ON')
        cursor.execute('''DECLARE @r INT;
            EXEC @r=sys.sp_getapplock @Resource=%s,@LockMode='Exclusive',
                @LockOwner='Transaction',@LockTimeout=30000;
            IF @r < 0 THROW 51000, 'Build lock acquisition failed', 1;''', ('reviewlens:' + build_id,))
        cursor.execute('SELECT manifest_sha256,review_count,label_count FROM rl.build WHERE build_id=%s', (build_id,))
        previous = cursor.fetchone()
        action = 'REUSED' if previous else 'CREATED'
        if previous:
            if previous != (digest, len(reviews), len(labels)):
                raise ValueError('SQL Server build lineage/counts mismatch.')
        else:
            cursor.execute('INSERT INTO rl.build(build_id,manifest_sha256,review_count,label_count) VALUES(%s,%s,%s,%s)',
                           (build_id, digest, len(reviews), len(labels)))
            cursor.executemany('INSERT INTO rl.review VALUES(%s,%s,%s,%s)',
                               [(build_id, r['review_id'], r['split'], r['comment']) for r in reviews],
                               batch_size=1000)
            if fail_after_reviews:
                raise RuntimeError('Injected failure after reviews, before labels.')
            cursor.executemany('INSERT INTO rl.label VALUES(%s,%s,%s,%s,%s)',
                               [(build_id, l['review_id'], l['aspect'], l['sentiment'], l['label_position']) for l in labels],
                               batch_size=1000)
        verify(conn, build_id, reviews, labels)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {'status': 'PASSED', 'action': action, 'build_id': build_id,
            'reviews': len(reviews), 'labels': len(labels), 'full_row_verification': True,
            'mart_reconciliation': True}
