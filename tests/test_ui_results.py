"""AppTest coverage for the results page (M3_CONTRACT §7.6).

These tests drive the real page through ``streamlit.testing.v1.AppTest``:

* an empty project shows the "no results yet" info and still arms the blindness
  flag (the page always exposes model labels);
* after an analysis has written result files (prepared via the workflow layer),
  the page lists them with per-file download buttons.

Everything uses the tiny ``examples/`` fixtures with two ``provider: mock``
coders; language is pinned to EN by the autouse conftest fixture.
"""

from __future__ import annotations

import os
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
    load_codebuch,
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import t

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
    return paths, config


def _seed_results(paths, config) -> None:
    """Code (mock) and analyze so the ergebnisse/ directory has result files."""
    codebuch = load_codebuch(paths.codebuch_yaml)
    codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
    db = Database(paths.db)
    db.init_schema()
    try:
        workflow.run_code(
            db, config, codebuch, codebuch_raw=codebuch_raw, env=os.environ,
            force_mock=True,
        )
        workflow.run_analyze(
            db, config, codebuch, codebuch_raw=codebuch_raw,
            ergebnisse=paths.ergebnisse, html_reports=True,
        )
    finally:
        db.close()


def _results_driver(root_str):
    from pathlib import Path

    from kodiak.config import project_paths
    from kodiak.ui import results

    results.render(project_paths(Path(root_str)))


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
def test_results_empty_project_shows_leer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths, _config = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _results_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    assert t("ui.results.intro") in [i.value for i in at.info]
    assert t("ui.results.leer") in [i.value for i in at.info]
    # The results page always exposes model labels → blindness flag armed.
    assert at.session_state["labels_gesehen"] is True


def test_results_lists_files_after_analysis(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths, config = _prepare_project(tmp_path)
    _seed_results(paths, config)

    at = AppTest.from_function(
        _results_driver, default_timeout=60, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    # Not empty → the file list rendered with download buttons.
    assert t("ui.results.leer") not in [i.value for i in at.info]
    download_buttons = [
        b for b in at.get("download_button") if b.label == t("ui.results.download")
    ]
    assert download_buttons, "no download buttons rendered"

    # Known result files are listed (written by run_analyze).
    listed = "\n".join(m.value for m in at.markdown)
    assert "reliabilitaet.json" in listed
    assert "datensatz.csv" in listed
    assert at.session_state["labels_gesehen"] is True


def test_results_generate_button_writes_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths, config = _prepare_project(tmp_path)
    # Code first (mock) so the analysis has codings to work with.
    codebuch = load_codebuch(paths.codebuch_yaml)
    codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
    db = Database(paths.db)
    db.init_schema()
    try:
        workflow.run_code(
            db, config, codebuch, codebuch_raw=codebuch_raw, env=os.environ,
            force_mock=True,
        )
    finally:
        db.close()

    at = AppTest.from_function(
        _results_driver, default_timeout=60, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    # Click generate → run_analyze writes reliabilitaet.json + html.
    generate = [b for b in at.button if b.label == t("ui.results.generieren")]
    assert generate, "no generate button rendered"
    generate[0].set_value(True)
    at.run()
    assert not at.exception

    assert (paths.ergebnisse / "reliabilitaet.json").exists()
    assert (paths.ergebnisse / "reliabilitaet.html").exists()
    expected = t("ui.results.erzeugt", dir=str(paths.ergebnisse))
    assert expected in [s.value for s in at.success]


# --------------------------------------------------------------------------- #
# M4 — dedicated download buttons for the time series and the methods report
# --------------------------------------------------------------------------- #
def test_results_special_downloads_appear_when_files_exist(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths, _config = _prepare_project(tmp_path, seed=False)

    paths.ergebnisse.mkdir(parents=True, exist_ok=True)
    (paths.ergebnisse / "zeitreihe.csv").write_text(
        "zeiteinheit,n_segmente\n2024-01,3\n", encoding="utf-8"
    )
    (paths.ergebnisse / "methodenbericht.md").write_text(
        "# Methods report\n", encoding="utf-8"
    )

    at = AppTest.from_function(
        _results_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    labels = [b.label for b in at.get("download_button")]
    assert t("ui.results.zeitreihe") in labels
    assert t("ui.results.methodenbericht") in labels
    # Both file names are listed.
    listed = "\n".join(m.value for m in at.markdown)
    assert "zeitreihe.csv" in listed
    assert "methodenbericht.md" in listed


def test_results_special_downloads_absent_when_files_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths, _config = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _results_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    labels = [b.label for b in at.get("download_button")]
    assert t("ui.results.zeitreihe") not in labels
    assert t("ui.results.methodenbericht") not in labels
