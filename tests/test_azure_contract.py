"""Portable contract failure cases; no Spark, SQL Server, private corpus or cloud needed."""
import json
import shutil
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from azure_contract import read_bundle, validate_rows


class AzureContractTests(unittest.TestCase):
    def setUp(self):
        self.reviews, self.labels, _, _ = read_bundle(ROOT / 'examples/azure/input')

    def test_orphan_and_duplicate_annotations_fail(self):
        orphan = deepcopy(self.labels)
        orphan[0]['review_id'] = 'missing'
        for labels in [orphan, self.labels + [self.labels[0]]]:
            with self.assertRaises(ValueError):
                validate_rows(self.reviews, labels)

    def test_split_loss_and_comment_corruption_fail(self):
        changed = deepcopy(self.reviews)
        changed[0]['comment'] = 'tampered'
        for reviews in [changed, [r for r in self.reviews if r['split'] != 'Test']]:
            with self.assertRaises(ValueError):
                validate_rows(reviews, self.labels)

    def test_absent_others_sentiment_and_wrong_label_order_fail(self):
        changed = deepcopy(self.labels)
        next(l for l in changed if l['aspect'] == 'OTHERS')['sentiment'] = 'Neutral'
        with self.assertRaises(ValueError):
            validate_rows(self.reviews, changed)
        changed = deepcopy(self.labels)
        changed[0]['label_position'] = 99
        with self.assertRaises(ValueError):
            validate_rows(self.reviews, changed)

    def test_input_hash_detects_edit_before_spark(self):
        with tempfile.TemporaryDirectory() as temporary:
            bundle = Path(temporary) / 'input'
            shutil.copytree(ROOT / 'examples/azure/input', bundle)
            with (bundle / 'reviews.jsonl').open('ab') as stream:
                stream.write(b'\n')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                read_bundle(bundle)

    def test_adf_parameters_match_notebook_contract(self):
        from check_azure_assets import check_assets
        self.assertEqual(check_assets()['status'], 'PASSED')
