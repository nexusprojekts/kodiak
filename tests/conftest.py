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

import pytest  # noqa: E402  (import after the sys.path bootstrap above)

from kodiak import i18n  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_language():
    """Reset the i18n catalog to the default language around every test.

    Tests run with the EN default (M2_CONTRACT §0). A test that switches the
    language (via ``main`` reading ``config.sprache`` or an explicit
    ``set_language``) must not leak that choice into the next test.
    """
    i18n.set_language("en")
    yield
    i18n.set_language("en")
