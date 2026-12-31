"""ML and AI layers built on the verified serving builds in ``data/serving``.

The data-engineering modules live in ``scripts/`` and import each other by bare name, so
that folder goes on the path here, exactly as ``dashboard/server.py`` does.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
