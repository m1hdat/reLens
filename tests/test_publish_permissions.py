"""Published builds must stay readable by other local accounts and later runs.

Regression: ``tempfile.TemporaryDirectory`` creates its folder with mode 0o700. Since
Python 3.12.4 Windows turns that mode into an owner-only ACL, children inherit it, and
``rename`` keeps it. Builds published that way could not be opened by any other user.
"""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_serving
import ingest_dataset


def windows_acl(path):
    """ACL lines without the path prefix; '(I)' marks an entry inherited from the parent."""
    result = subprocess.run(["icacls", str(path)], capture_output=True, check=True)
    text = result.stdout.decode("mbcs", errors="replace").replace(str(path), "")
    return sorted(line.strip() for line in text.splitlines() if ":(" in line)


class PublishPermissionTests(unittest.TestCase):
    def setUp(self):
        # Not TemporaryDirectory: its own restricted ACL would hide the regression.
        self.root = Path(tempfile.gettempdir()) / f"relens-acl-{uuid.uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)

    def publish_both(self, root):
        ingested, _ = ingest_dataset.publish_bundle(root, "a" * 64, {"rows.jsonl": b"{}\n"})
        served, _ = build_serving.publish(root, "b" * 64, {"model/Train/rows.jsonl": b"{}\n"})
        return [ingested, served]

    def test_build_has_the_same_access_as_a_plain_directory(self):
        for build in self.publish_both(self.root):
            control = build.parent / "control"
            control.mkdir()
            with self.subTest(build=build.parent.parent.name):
                if os.name == "nt":
                    self.assertEqual(windows_acl(build), windows_acl(control))
                else:
                    self.assertEqual(stat.S_IMODE(build.stat().st_mode),
                                     stat.S_IMODE(control.stat().st_mode))

    def test_staging_is_removed_after_success_and_failure(self):
        for build in self.publish_both(self.root):
            self.assertEqual([p.name for p in build.parent.iterdir()], [build.name])
        with self.assertRaises(TypeError):
            ingest_dataset.publish_bundle(self.root, "c" * 64, {"rows.jsonl": "text, not bytes"})
        base = self.root / "data" / "ingested" / f"v{ingest_dataset.SCHEMA_VERSION}"
        self.assertEqual([p.name for p in base.iterdir()], ["a" * 64])


if __name__ == "__main__":
    unittest.main()
