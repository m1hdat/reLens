"""Prove a PostgreSQL backup is usable: dump, restore into a throwaway database, compare.

python -X utf8 scripts/backup_restore.py [--output tmp/backups]

The dump and the source fingerprint read one exported MVCC snapshot, so writers may keep
committing during the drill. The source database is only read. Client tools come from
REVIEWLENS_PG_BIN, then PATH; their major version must not be older than the server.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from audit_dataset import ROOT, sha256, write_json
from warehouse_db import WarehouseError, local_config

SCHEMAS = ['core', 'ops', 'sim', 'ml']
RESTORE_NAME = re.compile(r'reviewlens_restore_[0-9a-f]{32}')


def configured_dsn(root=ROOT):
    value = os.environ.get('REVIEWLENS_DSN') or local_config(root).get('REVIEWLENS_DSN')
    if not value:
        raise WarehouseError('Chưa có REVIEWLENS_DSN hoặc .env.local; xem docs/WAREHOUSE.md.')
    return value


def client_tool(name):
    folder = os.environ.get('REVIEWLENS_PG_BIN')
    found = shutil.which(name, path=folder) if folder else shutil.which(name)
    if not found:
        raise WarehouseError(f'Không tìm thấy {name}; đặt REVIEWLENS_PG_BIN tới thư mục client PostgreSQL.')
    return found


def run_tool(name, dsn, arguments):
    """Connection details travel in the environment, never on the visible command line."""
    parts = conninfo_to_dict(dsn)
    env = {**os.environ, 'PGHOST': parts.get('host', ''), 'PGPORT': str(parts.get('port', 5432)),
           'PGUSER': parts.get('user', ''), 'PGPASSWORD': parts.get('password', ''),
           'PGDATABASE': parts['dbname']}
    process = subprocess.run([client_tool(name), '--no-password', *arguments], env=env, capture_output=True)
    if process.returncode:
        raise WarehouseError(f'{name} exited with code {process.returncode}')


def fingerprint(conn):
    """Row count and order-independent content hash of every base table."""
    result = {}
    tables = conn.execute('''SELECT schemaname, tablename FROM pg_tables
                             WHERE schemaname = ANY(%s) ORDER BY 1, 2''', (SCHEMAS,)).fetchall()
    for schema, table in tables:
        rows, digest = conn.execute(sql.SQL(
            "SELECT COUNT(*), md5(COALESCE(string_agg(h, '' ORDER BY h), '')) "
            'FROM (SELECT md5(t::text) AS h FROM {} t) hashed').format(sql.Identifier(schema, table))).fetchone()
        result[f'{schema}.{table}'] = {'rows': rows, 'md5': digest}
    if not result:
        raise WarehouseError('Database không có bảng warehouse nào để sao lưu.')
    return result


def dump(dsn, path):
    with psycopg.connect(dsn) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        # Rendering timestamps depends on the session; pin it so both sides hash the same text.
        conn.execute("SET LOCAL TimeZone = 'UTC'")
        snapshot = conn.execute('SELECT pg_export_snapshot()').fetchone()[0]
        run_tool('pg_dump', dsn, ['--format=custom', '--no-owner', '--no-privileges',
                                  f'--snapshot={snapshot}', f'--file={path}'])
        return fingerprint(conn)


def restore_and_compare(dsn, path, expected):
    name = 'reviewlens_restore_' + uuid.uuid4().hex
    target = make_conninfo(dsn, dbname=name)
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(name)))
        try:
            run_tool('pg_restore', target, ['--exit-on-error', '--single-transaction', '--no-owner',
                                            '--no-privileges', f'--dbname={name}', str(path)])
            with psycopg.connect(target) as conn:
                conn.execute("SET LOCAL TimeZone = 'UTC'")
                actual = fingerprint(conn)
        finally:
            if not RESTORE_NAME.fullmatch(name):
                raise RuntimeError('Unsafe disposable database name')
            admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
    different = sorted(t for t in set(expected) | set(actual) if expected.get(t) != actual.get(t))
    if different:
        raise WarehouseError('Bản phục hồi khác nguồn ở: ' + ', '.join(different))
    return actual


def run_drill(dsn, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    path = output / (datetime.now(timezone.utc).strftime('reviewlens-%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8] + '.dump')
    report = {'status': 'FAILED', 'stage': 'dump', 'started_at': datetime.now(timezone.utc).isoformat()}
    try:
        tick = time.monotonic()
        expected = dump(dsn, path)
        report['dump_seconds'] = round(time.monotonic() - tick, 3)
        report.update(dump_file=path.name, dump_bytes=path.stat().st_size, dump_sha256=sha256(path.read_bytes()),
                      stage='restore')
        tick = time.monotonic()
        restore_and_compare(dsn, path, expected)
        report.update(status='PASSED', stage='complete', tables=expected,
                      restore_and_verify_seconds=round(time.monotonic() - tick, 3))
    except (psycopg.Error, OSError, ValueError) as exc:
        # Driver messages may contain connection details; WarehouseError text is ours.
        report.update(error_class=type(exc).__name__, sqlstate=getattr(exc, 'sqlstate', None))
        if isinstance(exc, WarehouseError):
            report['error'] = str(exc)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path, default=ROOT / 'tmp/backups')
    args = parser.parse_args()
    report = run_drill(configured_dsn(), args.output)
    write_json(ROOT / 'reports/backup_restore_latest.json', report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['status'] == 'PASSED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
