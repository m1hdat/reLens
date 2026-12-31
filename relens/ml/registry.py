"""Immutable local model registry with a champion pointer and rollback.

models/v1/<model_id>/     weights.npz, model.json, manifest.json; never rewritten
models/champion.json      which model serves now
models/history.jsonl      every promotion, refusal and rollback

python -X utf8 -m relens.ml.registry show | rollback
"""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from relens import ROOT
from audit_dataset import sha256, write_json
from ingest_dataset import json_bytes, staging_directory
from relens.ml.model import AbsaModel

FILES = {"weights.npz", "model.json"}


class RegistryError(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Registry:
    def __init__(self, root=ROOT):
        self.base = Path(root) / "models"

    def folder(self, model_id):
        if not isinstance(model_id, str) or not re.fullmatch(r"[0-9a-f]{64}", model_id):
            raise RegistryError("A model ID has 64 lowercase hex characters.")
        return self.base / "v1" / model_id

    def publish(self, model, recipe, details):
        """Store the model under the hash of its recipe; an existing build is verified, not replaced."""
        files = model.to_files()
        model_id = sha256(json_bytes(recipe))
        destination = self.folder(model_id)
        hashes = {name: {"bytes": len(raw), "sha256": sha256(raw)} for name, raw in files.items()}
        if destination.exists():
            if self.manifest(model_id)["files"] != hashes:
                raise RegistryError("The same recipe produced different weights; training is not reproducible.")
            return model_id, "REUSED"
        manifest = {"model_id": model_id, "recipe": recipe, "files": hashes, "created_at": now(), **details}
        destination.parent.mkdir(parents=True, exist_ok=True)
        with staging_directory(destination.parent) as stage:
            bundle = stage / "bundle"
            bundle.mkdir()
            for name, raw in files.items():
                (bundle / name).write_bytes(raw)
            write_json(bundle / "manifest.json", manifest)
            bundle.rename(destination)
        return model_id, "CREATED"

    def manifest(self, model_id):
        manifest = json.loads((self.folder(model_id) / "manifest.json").read_bytes())
        if manifest["model_id"] != model_id or sha256(json_bytes(manifest["recipe"])) != model_id:
            raise RegistryError("Model manifest does not match its ID.")
        return manifest

    def load(self, model_id=None):
        """Return (model, manifest); the champion when no ID is given."""
        model_id = model_id or self.champion_id()
        if model_id is None:
            raise RegistryError("No champion yet; run python -m relens.ml.train.")
        manifest = self.manifest(model_id)
        if set(manifest["files"]) != FILES:
            raise RegistryError("Unexpected model file list.")
        files = {}
        for name, expected in manifest["files"].items():
            files[name] = (self.folder(model_id) / name).read_bytes()
            if sha256(files[name]) != expected["sha256"]:
                raise RegistryError("Model file was modified: " + name)
        return AbsaModel.from_files(files), manifest

    def champion_id(self):
        path = self.base / "champion.json"
        return json.loads(path.read_text(encoding="utf-8"))["model_id"] if path.exists() else None

    def record(self, event, **details):
        self.base.mkdir(parents=True, exist_ok=True)
        with (self.base / "history.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps({"at": now(), "event": event, **details}, ensure_ascii=False, sort_keys=True) + "\n")

    def history(self):
        path = self.base / "history.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def promote(self, model_id, reason, event="promoted"):
        self.load(model_id)      # an unreadable or modified model can never become champion
        previous = self.champion_id()
        write_json(self.base / "champion.json",
                   {"model_id": model_id, "previous_model_id": previous, "promoted_at": now(), "reason": reason})
        self.record(event, model_id=model_id, previous_model_id=previous, reason=reason)

    def rollback(self):
        path = self.base / "champion.json"
        current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not current.get("previous_model_id"):
            raise RegistryError("There is no previous champion to return to.")
        self.promote(current["previous_model_id"], "manual rollback", event="rolled_back")
        return current["previous_model_id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["show", "rollback"])
    args = parser.parse_args()
    registry = Registry()
    if args.command == "rollback":
        print("Champion is now", registry.rollback())
    champion = registry.champion_id()
    print(json.dumps({"champion": champion, "history": registry.history()[-10:]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
