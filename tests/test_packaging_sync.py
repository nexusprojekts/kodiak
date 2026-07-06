"""Packaging invariant: requirements.txt and pyproject.toml stay in sync (F32).

CLAUDE.md mandates that ``requirements.txt`` (pinned with ``==``) and the
``pyproject.toml`` package metadata are kept synchronous ("beide synchron
halten"). Nothing enforced that before, so a one-sided pin bump would ship
inconsistent metadata with no CI signal. This test parses both files and
asserts the runtime + dev pins are identical.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _parse_requirements(path: Path) -> dict[str, str]:
    """Map ``name.lower() -> pinned version`` from a ``==``-pinned requirements file."""
    pins: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        assert "==" in line, f"requirement not pinned with '==': {line!r}"
        name, version = line.split("==", 1)
        pins[name.strip().lower()] = version.strip()
    return pins


def _parse_pyproject() -> tuple[dict[str, str], dict[str, str]]:
    """Return ``(runtime, dev)`` pin maps from pyproject ``==`` dependency specs."""
    data = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]

    def _pins(specs: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for spec in specs:
            assert "==" in spec, f"pyproject dependency not pinned with '==': {spec!r}"
            name, version = spec.split("==", 1)
            out[name.strip().lower()] = version.strip()
        return out

    runtime = _pins(project.get("dependencies", []))
    dev = _pins(project.get("optional-dependencies", {}).get("dev", []))
    return runtime, dev


def test_requirements_and_pyproject_pins_match():
    req = _parse_requirements(_REPO_ROOT / "requirements.txt")
    runtime, dev = _parse_pyproject()

    # requirements.txt is the union of runtime + dev; both keys and versions match.
    assert {**runtime, **dev} == req


def test_pytest_is_a_dev_only_dependency():
    runtime, dev = _parse_pyproject()
    assert "pytest" in dev
    assert "pytest" not in runtime
