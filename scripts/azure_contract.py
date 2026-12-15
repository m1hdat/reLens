"""Portable, hash-checked input contract for local Spark and Databricks Volumes."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from audit_dataset import ASPECTS, ROOT, SENTIMENTS, SPLITS, parse_labels, sha256
from build_serving import load_ingestion, read_jsonl
from ingest_dataset import json_bytes, jsonl_bytes, validate_tables

INPUT_FILES = ('reviews.jsonl', 'review_labels.jsonl')


def validate_rows(reviews, labels):
    if not reviews or set(r['split'] for r in reviews) != set(SPLITS):
        raise ValueError('All three source splits must be present.')
    for review in reviews:
        if (not isinstance(review['review_id'], str)
                or not re.fullmatch(r'rv_[0-9a-f]{64}', review['review_id'])
                or not isinstance(review['comment'], str) or not review['comment'].strip()
                or review['content_sha256'] != sha256(review['comment'].encode('utf-8'))
                or type(review['n_star']) is not int or not 1 <= review['n_star'] <= 5):
            raise ValueError('Invalid review identity, text hash or rating.')
        parse_labels(review['label_raw'])
    for label in labels:
        if (label['aspect'] not in ASPECTS + ['OTHERS']
                or (label['aspect'] == 'OTHERS' and label['sentiment'] is not None)
                or (label['aspect'] != 'OTHERS' and label['sentiment'] not in SENTIMENTS)):
            raise ValueError('Invalid aspect/sentiment contract.')
    review_counts = Counter(r['split'] for r in reviews)
    splits = {r['review_id']: r['split'] for r in reviews}
    label_counts = Counter(splits.get(l['review_id']) for l in labels)
    audit = {'splits': {s: {'rows': review_counts[s], 'labels_including_others': label_counts[s]}
                        for s in SPLITS}}
    validate_tables(reviews, labels, audit)
    return {'reviews': len(reviews), 'labels': len(labels), 'reviews_per_split': dict(review_counts)}


def write_bundle(destination, reviews, labels, lineage):
    destination = Path(destination)
    validate_rows(reviews, labels)
    # An export is immutable; a caller chooses a new destination for a new input.
    destination.mkdir(parents=True, exist_ok=False)
    files = {'reviews.jsonl': jsonl_bytes(reviews), 'review_labels.jsonl': jsonl_bytes(labels)}
    manifest = {'schema_version': 1, 'lineage': lineage,
                'files': {name: {'sha256': sha256(raw), 'bytes': len(raw)} for name, raw in files.items()}}
    for name, raw in files.items():
        (destination / name).write_bytes(raw)
    (destination / 'input_manifest.json').write_bytes(json_bytes(manifest))
    return manifest


def read_bundle(folder):
    folder = Path(folder)
    raw_manifest = (folder / 'input_manifest.json').read_bytes()
    manifest = json.loads(raw_manifest)
    if manifest['schema_version'] != 1 or set(manifest['files']) != set(INPUT_FILES):
        raise ValueError('Unsupported input manifest.')
    rows = []
    for name in INPUT_FILES:
        raw = (folder / name).read_bytes()
        if manifest['files'][name] != {'sha256': sha256(raw), 'bytes': len(raw)}:
            raise ValueError('Input checksum mismatch: ' + name)
        rows.append(read_jsonl(raw, name))
    validate_rows(*rows)
    return *rows, manifest, sha256(raw_manifest)


def recipe(input_manifest_sha256):
    names = ['azure_contract.py', 'spark_training.py', 'sqlserver_warehouse.py',
             'audit_dataset.py', 'build_serving.py', 'ingest_dataset.py']
    return {'version': 1, 'input_manifest_sha256': input_manifest_sha256,
            'code_sha256': {name: sha256((ROOT / 'scripts' / name).read_bytes()) for name in names},
            'sql_sha256': sha256((ROOT / 'sql/azure_sqlserver.sql').read_bytes())}


def main():
    parser = argparse.ArgumentParser(description='Export an existing verified ingestion build for Spark.')
    parser.add_argument('--ingestion-build', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    reviews, labels, manifest, manifest_hash, audit = load_ingestion(ROOT, args.ingestion_build)
    write_bundle(args.output, reviews, labels, {
        'source_kind': 'registered_ingestion', 'ingestion_build_id': manifest['build_id'],
        'ingestion_manifest_sha256': manifest_hash,
        'source_snapshot_id': manifest['recipe']['source_snapshot_id'],
        'source_audit_status': audit['summary']['status'],
    })
    print(json.dumps({'status': 'EXPORTED', 'reviews': len(reviews), 'labels': len(labels)}))


if __name__ == '__main__':
    main()
