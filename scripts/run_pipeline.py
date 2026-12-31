"""One local command: audit -> ingestion -> serving, with durable run history.

python -X utf8 scripts/run_pipeline.py [--fail-on-warn] [--quarantine-invalid] [--recover-stale]
"""
import argparse
import ctypes
import json
import os
import re
import sys
import time
import traceback
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from audit_dataset import ROOT, run_audit, sha256, write_json, write_text_atomic
from audit_report import dataset_doc, duplicate_doc
from build_serving import run_serving
from ingest_dataset import run_ingestion
from validate_records import enforce_policy

STAGES = ['audit', 'ingestion', 'serving']
FINAL = {'SUCCESS', 'SUCCESS_WITH_WARNINGS', 'FAILED', 'PARTIAL', 'INTERRUPTED', 'BLOCKED'}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def process_identity(pid):
    """Read-only liveness check; never send signals to a Windows process."""
    if type(pid) is not int or pid <= 0:
        return {'state': 'unknown', 'creation': None}
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
            return {'state': 'alive', 'creation': None}
        except ProcessLookupError:
            return {'state': 'dead', 'creation': None}
        except PermissionError:
            return {'state': 'unknown', 'creation': None}
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        code = ctypes.get_last_error()
        return {'state': 'dead' if code in {87, 1168} else 'unknown', 'creation': None}
    try:
        exit_code = w.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return {'state': 'unknown', 'creation': None}
        created, exited, system, user = w.FILETIME(), w.FILETIME(), w.FILETIME(), w.FILETIME()
        creation = None
        if kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(system), ctypes.byref(user)):
            creation = str((created.dwHighDateTime << 32) | created.dwLowDateTime)
        return {'state': 'alive' if exit_code.value == 259 else 'dead', 'creation': creation}
    finally:
        kernel.CloseHandle(handle)


class PipelineBlocked(ValueError):
    pass


def recover_owner(root, owner):
    rid = owner.get('run_id', '')
    if not re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{12}', rid):
        raise PipelineBlocked('Lock có run_id không hợp lệ; cần kiểm tra thủ công.')
    current = process_identity(owner.get('pid'))
    recycled = (current['state'] == 'alive' and current['creation'] is not None
                and owner.get('process_creation') is not None and current['creation'] != owner['process_creation'])
    if current['state'] != 'dead' and not recycled:
        raise PipelineBlocked('Process giữ lock còn sống hoặc chưa xác minh được; không tự chiếm lock.')
    folder = root / 'reports' / 'pipeline_runs' / rid
    path = folder / 'run.json'
    if not path.exists():
        raise PipelineBlocked('Không tìm thấy lịch sử của lock; cần kiểm tra thủ công.')
    previous = json.loads(path.read_text(encoding='utf-8'))
    if previous.get('run_id') != rid:
        raise PipelineBlocked('Lock và lịch sử không khớp.')
    recovered_at = utc_now()
    if previous['status'] not in FINAL:
        previous.update(status='INTERRUPTED', finished_at=recovered_at,
                        error='Owner process đã dừng trước khi hoàn tất; không coi artifact cũ là kết quả mới.')
        for stage in previous['stages']:
            if stage['status'] == 'RUNNING':
                stage.update(status='INTERRUPTED', finished_at=recovered_at)
            elif stage['status'] == 'PENDING':
                stage.update(status='SKIPPED', reason='Owner interrupted')
    previous['lock_recovered_at'] = recovered_at
    write_json(path, previous)
    event_path = folder / 'events.jsonl'
    sequence = len(event_path.read_text(encoding='utf-8').splitlines()) + 1 if event_path.exists() else 1
    with event_path.open('a', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps({'sequence': sequence, 'run_id': rid, 'at': recovered_at,
                                 'event': 'stale_lock_recovered', 'status': previous['status']}, ensure_ascii=False) + '\n')
    return rid


@contextmanager
def pipeline_lock(root, run_id, recover_stale=False):
    path = root / 'reports' / 'pipeline.lock'
    recovered = None
    for _ in range(2):
        try:
            stream = path.open('x', encoding='utf-8')
            break
        except FileExistsError:
            if not recover_stale:
                raise PipelineBlocked('Pipeline đang có lock. Dùng --recover-stale chỉ khi process cũ đã dừng.') from None
            try:
                original = path.read_bytes()
                owner = json.loads(original)
                recovered = recover_owner(root, owner)
                if path.read_bytes() != original:
                    raise PipelineBlocked('Lock thay đổi trong lúc kiểm tra; không xóa.')
                path.unlink()
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise PipelineBlocked(str(exc)) from exc
    else:
        raise PipelineBlocked('Không lấy được lock.')
    with stream:
        identity = process_identity(os.getpid())
        json.dump({'run_id': run_id, 'pid': os.getpid(), 'process_creation': identity['creation'],
                   'started_at': utc_now()}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        yield recovered
    finally:
        # Chỉ xóa lock do chính lần chạy này tạo, không đụng lock đã bị thay đổi.
        if path.exists():
            try:
                if json.loads(path.read_text(encoding='utf-8')).get('run_id') == run_id:
                    path.unlink()
            except (OSError, ValueError):
                pass


def run_pipeline(root=ROOT, fail_on_warn=False, quarantine_invalid=False, recover_stale=False):
    root = Path(root).resolve()
    reports = root / 'reports'
    reports.mkdir(exist_ok=True)
    rid = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:12]
    folder = reports / 'pipeline_runs' / rid
    folder.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    record = {'run_id': rid, 'status': 'PENDING', 'started_at': utc_now(), 'finished_at': None,
              'pid': os.getpid(), 'python_version': sys.version.split()[0],
              'options': {'fail_on_warn': fail_on_warn, 'quarantine_invalid': quarantine_invalid, 'recover_stale': recover_stale},
              'stages': [{'name': s, 'status': 'PENDING'} for s in STAGES], 'outputs': {},
              'report_directory': folder.relative_to(root).as_posix(),
              'runner_sha256': sha256(Path(__file__).read_bytes())}
    sequence, active = 0, False

    def emit(event, **extra):
        nonlocal sequence
        sequence += 1
        row = {'sequence': sequence, 'run_id': rid, 'at': utc_now(), 'event': event, **extra}
        with (folder / 'events.jsonl').open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        record['last_event_sequence'] = sequence
        write_json(folder / 'run.json', record)
        if active:
            write_json(reports / 'pipeline_latest.json', record)

    emit('attempt_created')
    context = {}
    current = None
    try:
        with pipeline_lock(root, rid, recover_stale) as recovered:
            active = True
            record['status'] = 'RUNNING'
            if recovered:
                record['recovered_run_id'] = recovered
            emit('run_started')
            try:
                for current in record['stages']:
                    name = current['name']
                    current.update(status='RUNNING', started_at=utc_now())
                    stage_started = time.monotonic()
                    emit('stage_started', stage=name)
                    if name == 'audit':
                        audit = run_audit(root)
                        context['audit'] = audit
                        write_json(folder / 'audit.json', audit)
                        write_json(reports / 'data_audit.json', audit)
                        write_text_atomic(root / 'docs/DATASET.md', dataset_doc(audit))
                        write_text_atomic(reports / 'duplicate_candidates.md', duplicate_doc(audit))
                        current['result'] = {'audit_report_id': audit['report_id'], 'summary': audit['summary'],
                                             'report_path': (folder / 'audit.json').relative_to(root).as_posix()}
                        enforce_policy(audit, quarantine_invalid=quarantine_invalid, fail_on_warn=fail_on_warn)
                    elif name == 'ingestion':
                        result = run_ingestion(root, fail_on_warn=fail_on_warn, quarantine_invalid=quarantine_invalid)
                        context['ingestion'] = result
                        current['result'] = result
                        record['outputs'].update(ingestion_build_id=result['build_id'], ingestion_directory=result['output_directory'])
                        if result['audit_report_id'] != context['audit']['report_id']:
                            raise ValueError('Nguồn/audit đổi giữa các bước; không chuyển tiếp serving.')
                    else:
                        result = run_serving(root, ingestion_build=context['ingestion']['build_id'])
                        current['result'] = result
                        record['outputs'].update(serving_id=result['serving_id'], serving_directory=result['output_directory'])
                    current.update(status='SUCCEEDED', finished_at=utc_now(), duration_ms=round((time.monotonic() - stage_started) * 1000, 3))
                    emit('stage_finished', stage=name, status='SUCCEEDED')
                    if name == 'ingestion' and context['ingestion']['status'] == 'SUCCESS_WITH_QUARANTINE':
                        record['status'] = 'PARTIAL'
                        break
                if record['status'] == 'RUNNING':
                    record['status'] = 'SUCCESS_WITH_WARNINGS' if context['audit']['summary']['warn_checks'] else 'SUCCESS'
            except KeyboardInterrupt:
                record['status'] = 'INTERRUPTED'
                record['error'] = 'Người chạy đã ngắt pipeline.'
                if current and current['status'] == 'RUNNING':
                    current.update(status='INTERRUPTED', finished_at=utc_now())
                emit('run_interrupted')
            except Exception as exc:
                record['status'] = 'FAILED'
                record['error'] = f'{type(exc).__name__}: {exc}'
                if current and current['status'] == 'RUNNING':
                    current.update(status='FAILED', finished_at=utc_now(), error=record['error'])
                write_text_atomic(folder / 'error.log', traceback.format_exc())
                emit('stage_failed', stage=current['name'] if current else None, error=record['error'])
            for stage in record['stages']:
                if stage['status'] == 'PENDING':
                    stage.update(status='SKIPPED', reason='Upstream did not produce a complete successful result')
                    emit('stage_skipped', stage=stage['name'], reason=stage['reason'])
            record.update(finished_at=utc_now(), duration_ms=round((time.monotonic() - started) * 1000, 3))
            emit('run_finished', status=record['status'], outputs=record['outputs'])
    except PipelineBlocked as exc:
        record.update(status='BLOCKED', error=str(exc), finished_at=utc_now(), duration_ms=round((time.monotonic() - started) * 1000, 3))
        for stage in record['stages']:
            stage.update(status='SKIPPED', reason='Pipeline lock not acquired')
        # Không ghi đè latest của process đang chạy; attempt bị chặn vẫn có log riêng.
        emit('run_blocked', reason=str(exc))
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fail-on-warn', action='store_true')
    parser.add_argument('--quarantine-invalid', action='store_true')
    parser.add_argument('--recover-stale', action='store_true')
    args = parser.parse_args()
    try:
        result = run_pipeline(fail_on_warn=args.fail_on_warn, quarantine_invalid=args.quarantine_invalid,
                              recover_stale=args.recover_stale)
    except OSError as exc:
        print(f'Pipeline history could not be written: {exc}', file=sys.stderr)
        return 1
    print('Run:', result['run_id'], '|', result['status'])
    for stage in result['stages']:
        print(' ', stage['name'], '->', stage['status'])
    print('History:', result['report_directory'] + '/run.json')
    if result.get('error'):
        print('Reason:', result['error'])
    if result['status'] in {'SUCCESS', 'SUCCESS_WITH_WARNINGS'}:
        return 0
    return 2 if result['status'] == 'PARTIAL' else 130 if result['status'] == 'INTERRUPTED' else 1


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
