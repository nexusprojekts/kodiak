"""AppTest coverage for the pilot page (M3_CONTRACT §7.5).

These tests drive the real page through ``streamlit.testing.v1.AppTest``:

* the page renders on a fresh project with the correct inputs (sample size,
  order-test checkbox, start button, intro info);
* a full pilot round with two ``provider: mock`` coders runs *through* the page
  — the background thread + poll loop is exercised end to end within a single
  ``at.run()`` — and the diagnostic result sections appear afterwards, with the
  session's blindness flag armed;
* the order-test table renders when ``order_test`` is present and the skip info
  shows when ``order_test_uebersprungen`` is set (both via a canned
  ``PilotResult`` injected by monkeypatching ``workflow.run_pilot``, so these
  render-assertions stay fast and deterministic).

Everything uses the tiny ``examples/`` fixtures; language is pinned to EN by the
autouse conftest fixture, so assertions use the English reference strings via
``t()``.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from streamlit.testing.v1 import AppTest

from kodiak import workflow
from kodiak.config import (
    Config,
    ImportConfig,
    ModellConfig,
    ProjektConfig,
    init_project,
    project_paths,
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.reliability import AlphaResult, ReliabilityReport
from kodiak.workflow import PilotResult, VerteilungsVergleich

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLES = _REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Project fixture (mirrors tests/test_ui_dashboard.py)
# --------------------------------------------------------------------------- #
def _prepare_project(tmp_path: Path, *, seed: bool = True):
    """Create a prepared project (config + codebook + example data) under tmp."""
    root = tmp_path / "projekte" / "beispiel"
    paths = init_project(str(root))

    shutil.copy(
        _EXAMPLES / "beispiel_daten.csv", paths.eingang / "beispiel_daten.csv"
    )
    shutil.copy(_EXAMPLES / "beispiel_codebuch.yaml", paths.codebuch_yaml)

    config = Config(
        sprache="en",
        projekt=ProjektConfig(name="beispiel", beschreibung="original text"),
        import_=ImportConfig(
            importer="generic_csv",
            params={
                "datei": "daten/eingang/beispiel_daten.csv",
                "spalten": {
                    "id": "id",
                    "text": "text",
                    "datum": "datum",
                    "meta": ["quelle"],
                },
            },
        ),
        # Two mock coders → pairwise consistency + potential dissent cases.
        modelle=[
            ModellConfig(name="mock-a", provider="mock"),
            ModellConfig(name="mock-b", provider="mock"),
        ],
    )
    save_config(config, paths.config_yaml)

    if seed:
        db = Database(paths.db)
        db.init_schema()
        try:
            workflow.run_import(db, config, project_dir=paths.root)
            workflow.run_segment(db, config)
        finally:
            db.close()
    return paths


def _by_key(elements, key: str):
    """Return the AppTest element with the given widget key (or fail)."""
    for element in elements:
        if getattr(element, "key", None) == key:
            return element
    raise AssertionError(
        f"no element with key {key!r} (have: "
        f"{[getattr(e, 'key', None) for e in elements]})"
    )


def _pilot_driver(root_str):
    from pathlib import Path

    from kodiak.config import project_paths
    from kodiak.ui import pilot

    pilot.render(project_paths(Path(root_str)))


def _canned_result(*, order_test=None, order_test_uebersprungen=None) -> PilotResult:
    """A minimal, valid PilotResult for render-only assertions."""
    report = ReliabilityReport(
        per_variable={
            "sentiment": AlphaResult(
                variable="sentiment",
                messniveau="nominal",
                alpha=0.5,
                n_units=5,
                n_coders=2,
                percent_agreement=0.8,
                ci_low=0.2,
                ci_high=0.7,
            )
        },
        pairwise={},
        coder_names={1: "mock-a", 2: "mock-b"},
        scope="diagnostic",
        coder_group="llm",
    )
    return PilotResult(
        sample_ids=[1, 2, 3],
        prompt_version_id=1,
        stats={
            "mock-a": {"n_ok": 5, "n_invalid": 0},
            "mock-b": {"n_ok": 5, "n_invalid": 0},
        },
        report=report,
        confusion=[],
        dissens=[],
        order_test=order_test,
        order_test_uebersprungen=order_test_uebersprungen,
        paused=False,
    )


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
def test_pilot_page_renders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _pilot_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    assert t("ui.pilot.intro") in [i.value for i in at.info]
    assert t("ui.pilot.n_label") in [w.label for w in at.number_input]
    assert t("ui.pilot.order_label") in [w.label for w in at.checkbox]
    assert t("ui.pilot.start") in [b.label for b in at.button]


def test_pilot_run_with_mock(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_function(
        _pilot_driver, default_timeout=120, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    # Keep the sample small so the mock run stays fast; then start the pilot.
    at.number_input(key="pilot_n").set_value(5)
    _by_key(at.button, "pilot_start").set_value(True)
    at.run()
    assert not at.exception

    # Pilot codings landed in the DB (5 segments × 2 vars × 2 coders).
    db = Database(paths.db)
    db.init_schema()
    try:
        assert db.count_codings() > 0
    finally:
        db.close()

    # Diagnostic result sections rendered.
    assert t("ui.pilot.konsistenz") in [s.value for s in at.subheader]
    assert t("ui.pilot.naechste_schritte") in [i.value for i in at.info]
    # Per-model stats line (contains the model name and "valid").
    assert any(
        "mock-a" in m.value and "valid" in m.value for m in at.markdown
    ), [m.value for m in at.markdown]
    # The pilot revealed model labels → blindness flag armed.
    assert at.session_state["labels_gesehen"] is True


def test_pilot_order_test_table_rendered(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    order = [
        VerteilungsVergleich(
            variable="sentiment",
            coder_name="mock-a",
            kategorien=["pos", "neg"],
            anteil_original=[0.6, 0.4],
            anteil_permutiert=[0.4, 0.6],
            max_verschiebung=0.2,
        )
    ]
    monkeypatch.setattr(
        workflow, "run_pilot", lambda *a, **k: _canned_result(order_test=order)
    )

    at = AppTest.from_function(
        _pilot_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    _by_key(at.button, "pilot_start").set_value(True)
    at.run()
    assert not at.exception

    assert t("ui.pilot.order_titel") in [s.value for s in at.subheader]
    order_cols = {
        t("ui.pilot.order_spalte_original"),
        t("ui.pilot.order_spalte_permutiert"),
        t("ui.pilot.order_spalte_shift"),
    }
    assert any(
        order_cols <= set(el.value.columns) for el in at.dataframe
    ), [list(el.value.columns) for el in at.dataframe]


def test_pilot_order_test_skipped_info(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    skip_msg = "order test skipped — no nominal variable"
    monkeypatch.setattr(
        workflow,
        "run_pilot",
        lambda *a, **k: _canned_result(order_test_uebersprungen=skip_msg),
    )

    at = AppTest.from_function(
        _pilot_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    _by_key(at.button, "pilot_start").set_value(True)
    at.run()
    assert not at.exception

    assert t("ui.pilot.order_titel") in [s.value for s in at.subheader]
    assert skip_msg in [i.value for i in at.info]
