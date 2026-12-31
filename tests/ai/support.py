"""Shared fixtures: a synthetic project, a small trained model and an offline embedder."""
import sys
import tempfile
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from relens.ai.embed import DIMENSION
from relens.ai.search import build_index
from relens.data import load_dataset
from relens.ml.model import plain
from relens.ml.registry import Registry
from relens.ml.train import LADDER, train
from relens.service import Service
from relens.synthetic import create_project
from run_pipeline import run_pipeline


class HashEmbedder:
    """Bag of accent-free words hashed to 384 dimensions, so tests need no download.

    The first component is constant: like E5, unrelated texts still get a high similarity.
    """
    name = "hash-embedder-for-tests"

    def _encode(self, texts):
        out = np.zeros((len(texts), DIMENSION), np.float32)
        for row, text in zip(out, texts, strict=True):
            for word in plain(text).split():
                row[1 + zlib.crc32(word.encode()) % (DIMENSION - 1)] += 1
            row /= max(np.linalg.norm(row), 1e-9)
            row[0] = 1.5
        return out / np.linalg.norm(out, axis=1, keepdims=True)

    queries = passages = _encode


def create_service_project(root):
    """CSV files to a trained champion and a built index, through the real code path."""
    create_project(root, sizes=(400, 150, 150))
    status = run_pipeline(root)
    assert status["status"] == "SUCCESS_WITH_WARNINGS", status
    train(root, ladder=[LADDER[-1]], jobs=2, log=lambda *_: None)
    model, manifest = Registry(root).load()
    build_index(root, load_dataset(root), model, manifest["model_id"], HashEmbedder())
    return root


class ServiceProject:
    """Mixin that builds the project once per test class."""
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = create_service_project(Path(temporary.name) / "project")
        cls.service = Service.load(cls.root, HashEmbedder())
