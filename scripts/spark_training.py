"""PySpark feature/target projection with Python-reference parity and immutable Parquet builds."""
import json
import shutil
import tempfile
from pathlib import Path

from audit_dataset import ASPECTS, SPLITS, sha256
from azure_contract import read_bundle, recipe, validate_rows
from build_serving import make_views, read_jsonl
from ingest_dataset import json_bytes


def training_frames(spark, reviews, labels):
    from pyspark.sql import functions as F
    # Explicit schemas prevent an all-null OTHERS-only batch from inferring a wrong type.
    r = spark.createDataFrame([(r['review_id'], r['split'], r['comment']) for r in reviews],
                              'review_id string, split string, comment string')
    l = spark.createDataFrame([(l['review_id'], l['aspect'], l['sentiment']) for l in labels],
                              'review_id string, aspect string, sentiment string')
    aggregates = []
    for i, aspect in enumerate(ASPECTS + ['OTHERS']):
        aggregates.append(F.max(F.when(F.col('aspect') == aspect, 1).otherwise(0)).alias(f'p{i}'))
        if aspect != 'OTHERS':
            aggregates.append(F.max(F.when(F.col('aspect') == aspect, F.col('sentiment'))).alias(f's{i}'))
    joined = r.select('review_id', 'split').join(l.groupBy('review_id').agg(*aggregates), 'review_id', 'left')
    presence, sentiments, mask = [], [], []
    for i, aspect in enumerate(ASPECTS + ['OTHERS']):
        presence += [F.lit(aspect), F.coalesce(F.col(f'p{i}'), F.lit(0))]
        if aspect != 'OTHERS':
            sentiments += [F.lit(aspect), F.col(f's{i}')]
            mask += [F.lit(aspect), F.coalesce(F.col(f'p{i}'), F.lit(0))]
    targets = joined.select('review_id', 'split', F.create_map(*presence).alias('aspect_presence'),
                            F.create_map(*sentiments).alias('sentiments'),
                            F.create_map(*mask).alias('sentiment_mask'))
    return r, targets


def assert_same(actual, expected):
    # Comparison is deliberately independent of Spark's partition/row/map ordering.
    canonical = lambda rows: sorted(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows)
    if canonical(actual) != canonical(expected):
        raise ValueError('Spark training output differs from the existing Python serving contract.')


def verify_training(spark, folder, reviews, labels):
    reference, _ = make_views(reviews, labels)
    for split in SPLITS:
        for kind in ['features', 'targets']:
            expected = read_jsonl(reference[f'model/{split}/{kind}.jsonl'], kind)
            frame = spark.read.parquet(str(Path(folder) / 'model' / split / kind))
            assert_same([r.asDict(recursive=True) for r in frame.collect()], expected)


def read_artifact(folder):
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    if sha256(json_bytes(manifest['recipe'])) != manifest['build_id']:
        raise ValueError('Artifact build identity mismatch.')
    actual = {p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}
    if actual != set(manifest['files']) | {'manifest.json'}:
        raise ValueError('Artifact has missing or unexpected files.')
    for name, digest in manifest['files'].items():
        path = folder / name
        if path.is_symlink() or sha256(path.read_bytes()) != digest:
            raise ValueError('Artifact checksum mismatch.')
    reviews, labels, source, source_hash = read_bundle(folder)
    if source_hash != manifest['recipe']['input_manifest_sha256']:
        raise ValueError('Artifact input lineage mismatch.')
    if validate_rows(reviews, labels) != manifest['counts']:
        raise ValueError('Artifact counts mismatch.')
    return reviews, labels, manifest


def run_transform(spark, input_root, output_root):
    reviews, labels, source, source_hash = read_bundle(input_root)
    build_recipe = recipe(source_hash)
    build_id = sha256(json_bytes(build_recipe))
    base = Path(output_root)
    base.mkdir(parents=True, exist_ok=True)
    destination = base / build_id
    if destination.exists():
        old_reviews, old_labels, old = read_artifact(destination)
        if old['recipe'] != build_recipe:
            raise ValueError('Existing build has a different recipe.')
        verify_training(spark, destination, old_reviews, old_labels)
        return {'status': 'PASSED', 'action': 'REUSED', 'build_id': build_id,
                'output_directory': str(destination), 'counts': old['counts']}
    features, targets = training_frames(spark, reviews, labels)
    features.cache()
    targets.cache()
    try:
        with tempfile.TemporaryDirectory(prefix='.spark-stage-', dir=base) as temporary:
            stage = Path(temporary) / 'bundle'
            stage.mkdir()
            for name in ['reviews.jsonl', 'review_labels.jsonl', 'input_manifest.json']:
                shutil.copyfile(Path(input_root) / name, stage / name)
            for split in SPLITS:
                for kind, frame in [('features', features), ('targets', targets)]:
                    frame.where(frame['split'] == split).drop('split').write.mode('errorifexists').parquet(
                        str(stage / 'model' / split / kind))
            verify_training(spark, stage, reviews, labels)
            manifest = {'build_id': build_id, 'recipe': build_recipe,
                        'counts': validate_rows(reviews, labels), 'lineage': source['lineage'],
                        'files': {p.relative_to(stage).as_posix(): sha256(p.read_bytes())
                                  for p in stage.rglob('*') if p.is_file()}}
            (stage / 'manifest.json').write_bytes(json_bytes(manifest))
            stage.rename(destination)
    finally:
        features.unpersist()
        targets.unpersist()
    return {'status': 'PASSED', 'action': 'CREATED', 'build_id': build_id,
            'output_directory': str(destination), 'counts': manifest['counts']}
