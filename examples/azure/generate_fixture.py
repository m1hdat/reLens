"""Generate original synthetic reviews; no private corpus is read or redistributed."""
import csv
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from audit_dataset import COLUMNS, sha256
from azure_contract import write_bundle
from ingest_dataset import build_tables, json_bytes


def main():
    samples = {
        'Train': [('Pin tốt, dùng cả ngày 👌', '{BATTERY#Positive};{OTHERS};'),
                  ('Camera bình thường\nMàn hình đẹp', '{CAMERA#Neutral};{SCREEN#Positive};')],
        'Dev': [('Giá hơi cao', '{PRICE#Negative};'), ('Giao hàng hôm nay', '{OTHERS};')],
        'Test': [('Máy chạy nhanh', '{PERFORMANCE#Positive};'),
                 ('Pin yếu, camera chưa tốt', '{BATTERY#Negative};{CAMERA#Negative};')],
    }
    captured = {}
    for split, rows in samples.items():
        stream = io.StringIO(newline='')
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        for i, (comment, label) in enumerate(rows):
            writer.writerow([i, comment, 3, 'synthetic date', label])
        captured[f'data/{split}.csv'] = stream.getvalue().encode('utf-8')
    snapshot = 'synthetic:' + sha256(json_bytes({k: sha256(v) for k, v in captured.items()}))
    reviews, labels = build_tables(captured, snapshot)
    write_bundle(Path(__file__).parent / 'input', reviews, labels,
                 {'source_kind': 'synthetic_fixture', 'source_snapshot_id': snapshot,
                  'source_audit_status': 'NOT_APPLICABLE', 'scope': 'Original fixture; not benchmark data.'})
    print('Created synthetic Azure input fixture.')


if __name__ == '__main__':
    main()
