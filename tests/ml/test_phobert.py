"""Export and scoring for the PhoBERT comparison, plus the real notebook with a tiny model."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from relens import ROOT
from relens.data import load_dataset
from relens.ml import phobert
from relens.ml.train import LADDER, train
from relens.synthetic import create_project
from run_pipeline import run_pipeline

WRITE_SCRIPT = "%%writefile train_phobert.py\n"
HAS_TORCH = all(importlib.util.find_spec(m) for m in ["torch", "transformers"])


def notebook_cells():
    notebook = json.loads((ROOT / "notebooks/phobert_kaggle.ipynb").read_text(encoding="utf-8"))
    return ["".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "code"]


def perfect(split, epochs=2):
    """Probabilities that reproduce the annotations, for every epoch and both writing styles."""
    detection = np.where(split.presence == 1, 0.9, 0.1)
    sentiment = np.full((*split.sentiment.shape, 3), 0.1)
    rows, columns = np.nonzero(split.sentiment >= 0)
    sentiment[rows, columns, split.sentiment[rows, columns]] = 0.8
    return [np.broadcast_to(a, (epochs, 2, *a.shape)).astype(np.float16).copy() for a in [detection, sentiment]]


class PhobertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = create_project(Path(temporary.name) / "project", sizes=(300, 210, 210))
        assert run_pipeline(cls.root)["status"] == "SUCCESS_WITH_WARNINGS"
        train(cls.root, ladder=[LADDER[-1]], jobs=2, log=lambda *_: None)
        cls.bundle = Path(temporary.name) / "bundle.zip"
        cls.manifest = phobert.export(cls.root, cls.bundle, segment=lambda t: t)
        cls.splits = load_dataset(cls.root).splits

    def predictions(self, change=lambda runs: None, bundle_id=None):
        """A result file with two variants and two seeds, all perfect until ``change`` edits them."""
        runs = {}
        for variant in ["accents", "mixed"]:
            for seed in [1, 2]:
                run = {"details": {"bundle_id": bundle_id or self.manifest["bundle_id"], "epochs": 15, "saved_epochs": [9, 15]}}
                for name in ["dev", "test"]:
                    run[f"{name}.detection"], run[f"{name}.sentiment"] = perfect(self.splits[name.capitalize()])
                runs[variant, seed] = run
        change(runs)
        path = self.bundle.with_name(f"{self.id()}.npz")
        np.savez(path, **{f"{v}/{s}/{k}": np.array(json.dumps(a)) if k == "details" else a
                          for (v, s), run in runs.items() for k, a in run.items()})
        return path

    def test_bundle_has_no_test_labels_ids_or_contact_details(self):
        with zipfile.ZipFile(self.bundle) as archive:
            names, raw = archive.namelist(), {n: archive.read(n).decode() for n in archive.namelist()}
        self.assertEqual(sorted(names), ["dev.jsonl", "phobert_manifest.json", "test.jsonl", "train.jsonl"])
        rows = [json.loads(line) for line in raw["test.jsonl"].split("\n") if line]
        self.assertEqual({k for r in rows for k in r}, {"text", "plain"})
        self.assertEqual(len(rows), len(self.splits["Test"]))
        self.assertNotIn(self.splits["Train"].ids[0], "".join(raw.values()))
        self.assertEqual(phobert.clean("Gọi  0912 345 678 NHA, đẹppppp"), "Gọi [số điện thoại] NHA, đẹp")

    def test_perfect_predictions_score_one_and_beat_the_champion(self):
        report = phobert.compare(self.root, self.predictions())
        self.assertEqual(report["test"]["phobert_mean"]["strict_micro_f1"], 1.0)
        self.assertGreaterEqual(report["strict_difference"]["value"], 0)

    def test_unpacked_download_gives_the_same_report(self):
        path = self.predictions()
        folder = path.with_suffix("")
        with zipfile.ZipFile(path) as archive:
            archive.extractall(folder)
        self.assertEqual(phobert.compare(self.root, folder), phobert.compare(self.root, path))

    def test_choice_uses_dev_and_ignores_test(self):
        def change(runs):
            for (variant, _seed), run in runs.items():
                for name in ["dev", "test"]:
                    # On Dev only "mixed" epoch 2 is good. On Test that choice is bad and the rest is perfect.
                    good = np.zeros(2, bool) if variant == "accents" else np.array([False, True])
                    broken = ~good if name == "dev" else good
                    run[f"{name}.detection"][broken] = 1 - run[f"{name}.detection"][broken]
        report = phobert.compare(self.root, self.predictions(change))
        self.assertEqual(report["selected_on_dev"], {"variant": "mixed", "epoch": 15})
        self.assertLess(report["test"]["phobert_mean"]["strict_micro_f1"], 0.5)
        self.assertLess(report["strict_difference"]["ci95"][1], 0)

    def test_results_for_other_data_or_shapes_are_refused(self):
        with self.assertRaisesRegex(ValueError, "another bundle"):
            phobert.compare(self.root, self.predictions(bundle_id="0" * 64))

        def drop_review(runs):
            runs["mixed", 1]["test.detection"] = runs["mixed", 1]["test.detection"][:, :, 1:]

        def not_a_number(runs):
            runs["mixed", 1]["dev.sentiment"][0, 0, 0, 0, 0] = np.nan
        for change, message in [(drop_review, "unexpected number"), (not_a_number, "not probabilities")]:
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                phobert.compare(self.root, self.predictions(change))

    def test_notebook_carries_the_current_training_script(self):
        cell = next(c for c in notebook_cells() if c.startswith(WRITE_SCRIPT))
        script = (ROOT / "notebooks/train_phobert.py").read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(cell.removeprefix(WRITE_SCRIPT), script, "Copy notebooks/train_phobert.py into the notebook cell.")

    @unittest.skipUnless(HAS_TORCH, "needs torch and transformers")
    def test_heads_find_the_word_that_marks_an_aspect(self):
        """The notebook test below passes even if nothing is learned, as in round 1."""
        import torch
        specification = importlib.util.spec_from_file_location("train_phobert", ROOT / "notebooks/train_phobert.py")
        script = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(script)
        torch.manual_seed(0)
        words = torch.nn.Embedding(200, 64).requires_grad_(False)

        class Frozen(torch.nn.Module):
            config = types.SimpleNamespace(hidden_size=64)

            def forward(self, input_ids, attention_mask):
                return types.SimpleNamespace(last_hidden_state=words(input_ids) * 0.3)
        model = script.AspectModel(Frozen(), 10)
        ids = torch.randint(0, 200, (640, 20))
        ids[torch.arange(640), torch.randint(0, 20, (640,))] = torch.randint(0, 11, (640,))
        gold = torch.stack([(ids == a).any(1) for a in range(11)], 1).float()       # aspect a is present if word a occurs
        optimizer = torch.optim.AdamW(model.parameters(), lr=script.HEAD_LR)
        loss_of = torch.nn.functional.binary_cross_entropy_with_logits
        for step in range(200):
            rows = torch.arange(32) + 32 * (step % 20)
            optimizer.zero_grad()
            loss_of(model(ids[rows], torch.ones(32, 20))[0], gold[rows]).backward()
            optimizer.step()
        model.eval()
        with torch.no_grad():
            loss = loss_of(model(ids, torch.ones(640, 20))[0], gold).item()
        rate = gold.mean(0)
        guessing = -(rate * rate.log() + (1 - rate) * (1 - rate).log()).mean().item()
        self.assertLess(loss, guessing / 3)

    @unittest.skipUnless(HAS_TORCH, "needs torch and transformers")
    def test_notebook_runs_with_a_tiny_model(self):
        import torch
        from tokenizers import Tokenizer, models, pre_tokenizers, processors, trainers
        from transformers import PreTrainedTokenizerFast, RobertaConfig, RobertaModel
        work = self.bundle.parent / "notebook"
        with zipfile.ZipFile(self.bundle) as archive:
            archive.extractall(work / "input/private-dataset")
        # Same files as the real model: a fast tokenizer, a config and a .bin checkpoint.
        special = ["<s>", "<pad>", "</s>", "<unk>"]
        words = Tokenizer(models.WordLevel(unk_token="<unk>"))
        words.pre_tokenizer = pre_tokenizers.Whitespace()
        words.train_from_iterator([t for s in self.splits.values() for t in s.texts],
                                  trainers.WordLevelTrainer(special_tokens=special))
        words.post_processor = processors.TemplateProcessing(single="<s> $A </s>", special_tokens=[("<s>", 0), ("</s>", 2)])
        PreTrainedTokenizerFast(tokenizer_object=words, bos_token="<s>", eos_token="</s>", unk_token="<unk>",
                                pad_token="<pad>").save_pretrained(work / "model")
        config = RobertaConfig(vocab_size=words.get_vocab_size(), hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
                               intermediate_size=16, max_position_embeddings=258, pad_token_id=1)
        config.save_pretrained(work / "model")
        torch.save(RobertaModel(config).state_dict(), work / "model/pytorch_model.bin")

        secrets = types.ModuleType("kaggle_secrets")
        secrets.UserSecretsClient = lambda: types.SimpleNamespace(get_secret=lambda name: f"token-for-{name}")
        environment = {"RELENS_INPUT": str(work / "input"), "RELENS_OUTPUT": str(work / "output"),
                       "RELENS_EXTRA": f"--model {(work / 'model').as_posix()} --revision main --epochs 1 --seeds 1 --allow-cpu"}
        printed = io.StringIO()
        with mock.patch.dict(os.environ, environment), mock.patch.dict(sys.modules, kaggle_secrets=secrets), \
                contextlib.redirect_stdout(printed):
            scope = {}
            for cell in notebook_cells():
                if cell.startswith(WRITE_SCRIPT):
                    (work / "output").mkdir()
                    (work / "output/train_phobert.py").write_text(cell.removeprefix(WRITE_SCRIPT), encoding="utf-8")
                    continue
                exec("\n".join(line for line in cell.split("\n") if not line.startswith("!")), scope)
        self.assertNotIn("token-for", printed.getvalue())
        report = phobert.compare(self.root, work / "output/phobert_predictions.npz")
        self.assertEqual(len(report["training"]), 4)
        self.assertEqual(report["training"][0]["bundle_id"], self.manifest["bundle_id"])


if __name__ == "__main__":
    unittest.main()
