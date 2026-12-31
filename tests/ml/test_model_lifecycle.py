"""Training, registry, gate and drift on a synthetic project built by the real pipeline."""
import json
import shutil
import sys
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from relens.data import cross_split_test_duplicates, load_dataset
from relens.ml import monitor
from relens.ml.model import AbsaModel, Config
from relens.ml.registry import Registry, RegistryError
from relens.ml.train import LADDER, gate, train
from relens.synthetic import create_project
from relens.text import strip_accents
from run_pipeline import run_pipeline


class ModelLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = create_project(Path(temporary.name) / "project", sizes=(400, 210, 210))
        status = run_pipeline(cls.root)
        assert status["status"] == "SUCCESS_WITH_WARNINGS", status
        cls.report = train(cls.root, ladder=[LADDER[0], LADDER[-1]], jobs=2, log=lambda *_: None)
        cls.dataset = load_dataset(cls.root)
        cls.model, cls.manifest = Registry(cls.root).load()

    def copy_registry(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        shutil.copytree(self.root / "models", Path(temporary.name) / "models")
        return Registry(temporary.name)

    def test_first_model_is_promoted_and_beats_the_majority_baseline(self):
        self.assertEqual(self.report["decision"], "PROMOTED")
        self.assertEqual(Registry(self.root).champion_id(), self.report["model_id"])
        self.assertGreater(self.report["test"]["strict_micro_f1"], self.report["test"]["majority"]["strict_micro_f1"] + 0.3)

    def test_test_labels_cannot_influence_the_selected_model(self):
        fit, dev = self.dataset.splits["Train"], self.dataset.splits["Dev"]
        again = AbsaModel.fit(fit, self.model.config, jobs=1).tune_thresholds(dev)
        # Fitted from Train and Dev alone, on one thread: byte-identical to the stored model.
        self.assertEqual(again.to_files(), self.model.to_files())

    def test_rerun_reuses_the_build_and_keeps_the_champion(self):
        report = train(self.root, ladder=[LADDER[-1]], jobs=2, log=lambda *_: None)
        self.assertEqual((report["publish"], report["decision"]), ("REUSED", "UNCHANGED"))
        self.assertEqual(report["model_id"], self.report["model_id"])

    def test_two_opinions_in_one_sentence_keep_their_own_sentiment(self):
        found = {a["aspect"]: a for a in self.model.explain(["pin tụt nhanh nhưng camera chụp nét"])[0]}
        self.assertEqual(found["BATTERY"]["sentiment"], "Negative")
        self.assertEqual(found["CAMERA"]["sentiment"], "Positive")
        self.assertIn("pin tụt nhanh", found["BATTERY"]["evidence"])

    def test_batch_size_and_order_do_not_change_a_prediction(self):
        texts = self.dataset.splits["Test"].texts[:30]
        together = self.model.predict(texts)
        for i in (0, 7, 29):
            alone = self.model.predict([texts[i]])
            np.testing.assert_allclose(alone["probability"][0], together["probability"][i], atol=1e-6)
            np.testing.assert_array_equal(alone["sentiment"][0], together["sentiment"][i])

    def test_empty_and_unknown_text_is_safe(self):
        for text in ["", "👌", "zzz qqq"]:
            self.assertEqual(len(self.model.explain([text])), 1)

    def test_modified_model_is_not_loaded_or_promoted(self):
        registry = self.copy_registry()
        model_id = registry.champion_id()
        path = registry.folder(model_id) / "weights.npz"
        path.write_bytes(path.read_bytes()[:-1] + b"X")
        with self.assertRaises(RegistryError):
            registry.load()
        with self.assertRaises(RegistryError):
            registry.promote(model_id, "should fail")

    def test_rollback_returns_to_the_previous_champion(self):
        registry = self.copy_registry()
        first = registry.champion_id()
        second, _ = registry.publish(self.model, {"variant": 2}, {})
        registry.promote(second, "test")
        self.assertEqual(registry.rollback(), first)
        self.assertEqual(registry.champion_id(), first)
        self.assertEqual([h["event"] for h in registry.history()][-2:], ["promoted", "rolled_back"])

    def test_gate_refuses_regressions_that_an_average_would_hide(self):
        champion = deepcopy(self.manifest["dev_metrics"])
        champion["per_aspect"]["BATTERY"]["support"] = 100      # large enough to be guarded
        floor = {"strict_micro_f1": 0.1}
        self.assertEqual(gate(champion, champion, floor), [])
        worse = deepcopy(champion)
        worse["per_aspect"]["BATTERY"]["strict_f1"] -= 0.05
        self.assertIn("BATTERY", gate(worse, champion, floor)[0])
        fragile = {**champion, "strict_micro_f1_no_accents": champion["strict_micro_f1_no_accents"] - 0.1}
        self.assertIn("no_accents", gate(fragile, champion, floor)[0])
        self.assertTrue(gate({**champion, "strict_micro_f1": 0.05}, None, floor))

    def test_aspect_never_seen_in_training_is_never_predicted(self):
        train_split = self.dataset.splits["Train"]
        presence, sentiment = train_split.presence.copy(), train_split.sentiment.copy()
        presence[:, 9], sentiment[:, 9] = 0, -1
        model = AbsaModel.fit(replace(train_split, presence=presence, sentiment=sentiment), Config("no storage"), jobs=2)
        self.assertFalse(model.predict(["bộ nhớ lớn thoải mái"])["presence"][0, 9])

    def test_drift_is_quiet_on_similar_text_and_loud_on_changed_text(self):
        profile, texts = self.manifest["reference_profile"], self.dataset.splits["Test"].texts
        self.assertEqual(monitor.compare(self.model, profile, self.dataset.splits["Dev"].texts)["status"], "STABLE")
        self.assertEqual(monitor.compare(self.model, profile, [strip_accents(t) for t in texts])["status"], "ALERT")
        self.assertEqual(monitor.compare(self.model, profile, texts[:50])["status"], "TOO_SMALL")

    def test_modified_serving_file_is_refused(self):
        folder = self.root / "data/serving/v1" / self.dataset.serving_id
        path = folder / "model/Dev/targets.jsonl"
        original = path.read_bytes()
        try:
            path.write_bytes(original.replace(b"Positive", b"Negative", 1))
            with self.assertRaisesRegex(ValueError, "modified"):
                load_dataset(self.root)
        finally:
            path.write_bytes(original)

    def test_duplicates_come_only_from_test_and_manifest_has_no_review_text(self):
        duplicates = cross_split_test_duplicates(self.root, self.dataset)
        self.assertTrue(duplicates <= set(self.dataset.splits["Test"].ids))
        stored = json.dumps(self.manifest, ensure_ascii=False)
        self.assertFalse(any(t in stored for t in self.dataset.splits["Dev"].texts))


if __name__ == "__main__":
    unittest.main()
