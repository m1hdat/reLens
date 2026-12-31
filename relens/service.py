"""One place that loads the champion, the index and the answer generator for API and MCP."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from relens import ROOT
from relens.ai.answer import ExtractiveGenerator, ask
from relens.ml.registry import Registry
from relens.privacy import redact


class Unavailable(RuntimeError):
    """A component was not built or enabled; the message says how to fix it."""


@dataclass
class Service:
    model: object
    manifest: dict
    index: object = None
    index_error: str = "Search index is not loaded."
    generators: dict = field(default_factory=lambda: {"extractive": ExtractiveGenerator()})

    @classmethod
    def load(cls, root=None, embedder=None):
        root = Path(root or os.environ.get("RELENS_ROOT", ROOT))
        model, manifest = Registry(root).load()
        service = cls(model, manifest)
        try:
            from relens.ai.search import load_index
            if embedder is None:
                from relens.ai.embed import Embedder
                embedder = Embedder()
            service.index = load_index(root, model, manifest["model_id"], embedder)
        except (ImportError, OSError, ValueError, KeyError) as exc:
            # Classification still works without search, so report the gap instead of stopping.
            service.index_error = f"Search index unavailable ({type(exc).__name__}); run python -m relens.ai.search build."
        if os.environ.get("RELENS_ENABLE_CLAUDE") == "1":
            from relens.ai.claude import ClaudeGenerator
            service.generators["claude"] = ClaudeGenerator()
        return service

    def _index(self):
        if self.index is None:
            raise Unavailable(self.index_error)
        return self.index

    def analyze(self, texts):
        return self.model.explain(texts)

    def search(self, query, k=10, aspects=None, sentiment=None):
        found = self._index().search(query, k, aspects=aspects, sentiment=sentiment)
        hits = [{"review_id": h["review_id"], "text": redact(h["text"]), "similarity": h["similarity"]} for h in found["hits"]]
        return {**found, "hits": hits}

    def statistics(self, aspects=None):
        return self._index().statistics(aspects)

    def ask(self, question, generator="extractive"):
        if generator not in self.generators:
            raise Unavailable(f"Generator '{generator}' is not enabled on this server.")
        return ask(self._index(), question, self.generators[generator])

    def about(self):
        summary = self.manifest.get("test_summary", {})
        return {"model_id": self.manifest["model_id"], "created_at": self.manifest["created_at"],
                "config": self.manifest["recipe"]["config"]["name"], "serving_id": self.manifest["recipe"]["serving_id"],
                "test": {k: summary.get(k) for k in ["detection_micro_f1", "strict_micro_f1", "strict_micro_f1_ci95"]},
                "index_id": self.index.index_id if self.index else None, "generators": sorted(self.generators)}
