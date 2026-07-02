"""Pytest bootstrap: make the ``kodiak`` package importable from the repo root.

The project ships without an installed distribution (no ``pip install -e .``),
and ``tests/`` has no package marker, so pytest would otherwise only put the
``tests`` directory on ``sys.path``. Prepending the repository root lets every
test import ``kodiak`` when running ``pytest`` from the project root.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
