"""AppTest coverage for the advanced (prompt-stability) page (M5_CONTRACT §5).

These tests drive the real page through ``streamlit.testing.v1.AppTest``:

* the page renders on a prepared project with the diagnostic intro;
* generating paraphrases (mock) writes the paraphrase file and turns the page
  into per-paraphrase text areas;
* breaking a placeholder and saving surfaces the localized validation error,
  while a clean save reports success;
* a full stability round with two ``provider: mock`` coders runs *through* the
  page — the background thread + poll loop is exercised end to end — and the
  diagnostic alpha table (one row per model × variable) appears while
  ``ergebnisse/stabilitaet.json`` lands on disk;
* the German smoke test confirms the localized page title.

Everything uses the tiny ``examples/`` fixtures with two mock coders, so runs are
fast and offline. Language is pinned to EN by the autouse conftest fixture; the
German test flips it inside its own driver.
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
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.stability import PARAPHRASE_FILENAME

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLES = _REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Project fixture (mirrors tests/test_ui_pilot.py)
# --------------------------------------------------------------------------- #
def _prepare_project(tmp_path: Path, *, seed: bool = True, sprache: str = "en"):
    """Create a prepared project (config + codebook + example data) under tmp."""
    root = tmp_path / "projekte" / "beispiel"
    paths = init_project(str(root))

    shutil.copy(
        _EXAMPLES / "beispiel_daten.csv", paths.eingang / "beispiel_daten.csv"
    )
    shutil.copy(_EXAMPLES / "beispiel_codebuch.yaml", paths.codebuch_yaml)

    config = Config(
        sprache=sprache,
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
        # Two mock coders → alpha across prompt variants per model × variable.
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


def _advanced_driver(root_str, lang="en"):
    from pathlib import Path

    from kodiak import i18n
    from kodiak.config import project_paths
    from kodiak.ui import advanced

    i18n.set_language(lang)
    advanced.render(project_paths(Path(root_str)))


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
def test_advanced_page_renders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _advanced_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    assert t("ui.advanced.title") in [x.value for x in at.title]
    assert t("ui.advanced.stab_intro") in [i.value for i in at.info]
    assert t("ui.advanced.stab_n_label") in [w.label for w in at.number_input]
    assert t("ui.advanced.stab_mock") in [w.label for w in at.checkbox]
    # No paraphrase file yet → the generate affordance is offered.
    assert t("ui.advanced.stab_generate") in [b.label for b in at.button]


def test_advanced_generate_paraphrases_mock(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _advanced_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()

    _by_key(at.checkbox, "adv_stab_mock").set_value(True)
    _by_key(at.button, "adv_stab_generate").set_value(True)
    at.run()
    assert not at.exception

    # The paraphrase file was written and edit text areas now render.
    assert (paths.root / PARAPHRASE_FILENAME).exists()
    para_areas = [
        w for w in at.text_area if (w.key or "").startswith("adv_stab_para_")
    ]
    assert len(para_areas) == 5  # config default stabilitaet.paraphrasen


def test_advanced_save_broken_placeholder_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _advanced_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    _by_key(at.button, "adv_stab_generate").set_value(True)
    at.run()

    # Wipe the placeholders from the first paraphrase, then save → validation
    # error naming the 1-based index.
    _by_key(at.text_area, "adv_stab_para_0").set_value("no placeholders here")
    _by_key(at.button, "adv_stab_save").set_value(True)
    at.run()
    assert not at.exception

    assert t("error.stability.paraphrase_ungueltig", index=1) in [
        e.value for e in at.error
    ]


def test_advanced_save_valid_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _advanced_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    _by_key(at.button, "adv_stab_generate").set_value(True)
    at.run()

    # Save the generated (valid) paraphrases unchanged → success message.
    _by_key(at.button, "adv_stab_save").set_value(True)
    at.run()
    assert not at.exception

    para_path = paths.root / PARAPHRASE_FILENAME
    assert t("ui.advanced.stab_saved", pfad=para_path) in [
        s.value for s in at.success
    ]


def test_advanced_run_stability_mock(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_function(
        _advanced_driver, default_timeout=120, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    # Keep the sample small so the mock run stays fast; then start the run.
    _by_key(at.checkbox, "adv_stab_mock").set_value(True)
    at.number_input(key="adv_stab_n").set_value(5)
    _by_key(at.button, "adv_stab_start").set_value(True)
    at.run()
    assert not at.exception

    # Result artifact on disk.
    assert (paths.ergebnisse / "stabilitaet.json").exists()

    # Diagnostic result table: one row per model × variable (2 × 2 = 4).
    assert t("ui.advanced.stab_done") in [s.value for s in at.success]
    result_frames = [
        el.value
        for el in at.dataframe
        if t("report.stab.spalte_modell") in list(el.value.columns)
    ]
    assert result_frames, [list(el.value.columns) for el in at.dataframe]
    assert len(result_frames[0]) == 4


def test_advanced_page_de_smoke(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False, sprache="de")

    at = AppTest.from_function(
        _advanced_driver, default_timeout=30, args=(str(paths.root), "de")
    )
    at.run()
    assert not at.exception
    assert "Erweitert" in [x.value for x in at.title]
