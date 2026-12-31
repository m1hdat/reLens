"""Normalization and the evaluation protocol, checked on hand-computed cases."""
import sys
import unicodedata
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from relens.data import ASPECTS, DETECTION_ASPECTS, Split, build_split
from relens.ml.metrics import bootstrap, evaluate, expected_calibration_error, review_counts
from relens.text import normalize, split_clauses, strip_accents


def split_of(*reviews):
    """Each review maps an aspect to 0 Positive, 1 Neutral, 2 Negative."""
    presence = np.zeros((len(reviews), len(DETECTION_ASPECTS)), np.int8)
    sentiment = np.full((len(reviews), len(ASPECTS)), -1, np.int8)
    for i, labels in enumerate(reviews):
        for aspect, polarity in labels.items():
            presence[i, DETECTION_ASPECTS.index(aspect)] = 1
            if aspect != "OTHERS":
                sentiment[i, ASPECTS.index(aspect)] = polarity
    return Split([str(i) for i in range(len(reviews))], [""] * len(reviews), presence, sentiment)


class TextTests(unittest.TestCase):
    def test_unicode_forms_and_elongation_map_to_one_spelling(self):
        self.assertEqual(normalize(unicodedata.normalize("NFD", "Pin  ĐẸPPPPP\n")), "pin đẹp")
        self.assertEqual(normalize("xoong 2000 mAh"), "xoong 2000 mah")

    def test_accent_removal_covers_d_with_stroke(self):
        self.assertEqual(strip_accents("Đơ, tụt nhanh ưỡn 👌"), "Do, tut nhanh uon 👌")

    def test_contrast_words_split_clauses_and_short_text_survives(self):
        self.assertEqual(split_clauses("pin tốt nhưng camera mờ, giá cao"), ["pin tốt", "camera mờ", "giá cao"])
        self.assertEqual(split_clauses("ok"), ["ok"])


class MetricTests(unittest.TestCase):
    def test_strict_score_needs_the_right_sentiment(self):
        gold = split_of({"BATTERY": 0, "CAMERA": 2}, {"PRICE": 1})
        guess = split_of({"BATTERY": 0, "CAMERA": 0, "SCREEN": 0}, {"PRICE": 1})
        m = evaluate(gold, guess.presence, guess.presence, guess.sentiment, np.maximum(guess.sentiment, 0))
        # Detection: 3 right, 1 extra, 0 missed. Strict: CAMERA is both a false alarm and a miss.
        self.assertAlmostEqual(m["detection_micro_f1"], 6 / 7)
        self.assertAlmostEqual(m["strict_micro_f1"], 4 / 7)
        self.assertAlmostEqual(m["sentiment_accuracy"], 2 / 3)
        self.assertEqual(m["per_aspect"]["CAMERA"]["strict_tp"], 0)

    def test_others_is_reported_but_never_changes_the_headline(self):
        gold, guess = split_of({"BATTERY": 0, "OTHERS": 0}), split_of({"BATTERY": 0})
        m = evaluate(gold, guess.presence, guess.presence, guess.sentiment, np.maximum(guess.sentiment, 0))
        self.assertEqual(m["strict_micro_f1"], 1.0)
        self.assertEqual(m["per_aspect"]["OTHERS"]["fn"], 1)
        self.assertNotIn("strict_f1", m["per_aspect"]["OTHERS"])

    def test_paired_bootstrap_excludes_zero_only_for_a_real_difference(self):
        gold = split_of(*[{"BATTERY": 0}] * 200)
        right = review_counts(gold, gold.presence, gold.sentiment)["strict"]
        half = right.copy()
        half[::2] = [0, 1, 1]
        self.assertGreater(bootstrap(right, half, rounds=200)[0], 0)
        self.assertEqual(bootstrap(right, right, rounds=50), [0.0, 0.0])

    def test_calibration_error(self):
        self.assertAlmostEqual(expected_calibration_error([0.75] * 4, [1, 1, 1, 0]), 0.0)
        self.assertAlmostEqual(expected_calibration_error([1.0] * 4, [1, 1, 0, 0]), 0.5)

    def test_misaligned_targets_are_refused(self):
        with self.assertRaises(ValueError):
            build_split([{"review_id": "a", "comment": "x"}], [{"review_id": "b"}])


if __name__ == "__main__":
    unittest.main()
