"""AppTest coverage for the dashboard and settings pages (M2_CONTRACT §7).

These tests drive the real pages through ``streamlit.testing.v1.AppTest``:

* the five cards render with the seeded document/segment counts;
* a mock coding run started *through* the coding card writes codings — the
  background thread + poll loop is exercised end to end within a single script
  run (the loop runs inside ``at.run()``);
* the analysis card writes result files and renders an alpha table;
* saving a settings tab writes ``config.yaml`` on disk.

Everything uses the tiny ``examples/`` fixtures with two mock coders, so runs are
fast and offline. Language is pinned to EN by the autouse conftest fixture, so
assertions use the English reference strings via ``t()``.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from kodiak import workflow
from kodiak.config import (
    Config,
    ImportConfig,
    ModellConfig,
    ProjektConfig,
    RelevanzfilterConfig,
    init_project,
    load_codebuch,
    project_paths,
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.prompts import render_template_text

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLES = _REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Project fixture (built programmatically, seeded via the workflow layer)
# --------------------------------------------------------------------------- #
def _prepare_project(tmp_path: Path, *, seed: bool = True):
    """Create a prepared project (config + codebook + example data) under tmp.

    When ``seed`` is True the example corpus is imported and segmented directly
    through the workflow layer, so the dashboard opens onto real counts. The
    seeding connection is closed again; the dashboard opens its own (cached) one.
    """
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
        # Two mock coders → a meaningful (non-degenerate) inter-coder alpha.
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


def _prepare_filter_project(tmp_path: Path):
    """Prepared project with the relevance filter active (mock filter model).

    Segments are imported/segmented but left undecided (``offen``), so the filter
    card's status line and a mock filter run can be exercised. ``methode=beides``
    with a mock filter model keeps everything offline.
    """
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
        modelle=[ModellConfig(name="mock-a", provider="mock")],
        relevanzfilter=RelevanzfilterConfig(
            aktiv=True,
            methode="beides",
            schlagwoerter=["die", "und", "das", "e"],
            modell="mock-a",
        ),
    )
    save_config(config, paths.config_yaml)

    db = Database(paths.db)
    db.init_schema()
    try:
        workflow.run_import(db, config, project_dir=paths.root)
        workflow.run_segment(db, config)
    finally:
        db.close()
    return paths


def _wait_for_filter_done(paths, *, timeout: float = 60.0) -> dict:
    """Deadline-poll the project DB until no segment is undecided (or timeout).

    Synchronizes the test with the background filter worker without fixed
    sleeps: returns as soon as every verdict is durably committed (WAL +
    per-verdict commit), or after ``timeout`` with the last observed counts —
    the caller's assertions then fail with those counts as evidence.
    """
    deadline = time.monotonic() + timeout
    db = Database(paths.db)
    db.init_schema()
    try:
        while True:
            counts = db.count_segments_by_relevance()
            if counts["offen"] == 0 or time.monotonic() >= deadline:
                return counts
            time.sleep(0.1)
    finally:
        db.close()


def _by_key(elements, key: str):
    """Return the AppTest element with the given widget key (or fail)."""
    for element in elements:
        if getattr(element, "key", None) == key:
            return element
    raise AssertionError(f"no element with key {key!r} (have: "
                         f"{[getattr(e, 'key', None) for e in elements]})")


# --------------------------------------------------------------------------- #
# Drivers — self-contained scripts run by AppTest.from_function
# --------------------------------------------------------------------------- #
def _dashboard_driver(root_str):
    from pathlib import Path

    from kodiak.config import project_paths
    from kodiak.ui import dashboard

    dashboard.render(project_paths(Path(root_str)))


def _settings_driver(root_str):
    from pathlib import Path

    from kodiak.config import project_paths
    from kodiak.ui import settings

    settings.render(project_paths(Path(root_str)))


def _run_mock_coding(at: AppTest) -> None:
    """Toggle the mock model and click start; the poll loop runs inside .run()."""
    _by_key(at.checkbox, "dash_code_mock").set_value(True)
    _by_key(at.button, "dash_code_start").set_value(True)
    at.run()


def _dashboard_foreign_run_driver(root_str, key, foreign_db, model_name):
    """Seed a run bag tagged for a FOREIGN project, then render this dashboard."""
    import threading
    from pathlib import Path

    import streamlit as st

    from kodiak.config import project_paths
    from kodiak.ui import dashboard

    if key not in st.session_state:
        thread = threading.Thread(target=lambda: None)
        thread.start()
        thread.join()  # finished stub thread
        bag = {"thread": thread, "result_holder": {}, "project": foreign_db}
        if key == "code_run":
            bag["progress_dict"] = {model_name: None}
        else:
            bag["progress_holder"] = {"snapshot": None}
        st.session_state[key] = bag
    dashboard.render(project_paths(Path(root_str)))


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
def test_cards_render_with_seeded_counts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()

    assert not at.exception
    # 20 documents and 20 segments (ganzer_text → one segment per document).
    metric_values = [m.value for m in at.metric]
    assert metric_values.count("20") >= 2, metric_values
    # The five card titles are present as subheaders.
    subheaders = [s.value for s in at.subheader]
    for key in (
        "ui.dashboard.card_import.title",
        "ui.dashboard.card_segment.title",
        "ui.dashboard.card_code.title",
        "ui.dashboard.card_review.title",
        "ui.dashboard.card_analyze.title",
    ):
        assert t(key) in subheaders, (key, subheaders)
    # Review card shows the M3 human-coding status line (no codings yet → 0/0).
    captions = [c.value for c in at.caption]
    assert t("ui.dashboard.review.status", n=0, k=0) in captions, captions


def test_code_card_pilot_hint_toggles_with_csv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception
    # No pilotstichprobe.csv and no codings yet → the pilot recommendation shows.
    infos = [i.value for i in at.info]
    assert t("ui.dashboard.code.pilot_hinweis") in infos, infos

    # Once a pilot sample CSV exists, the recommendation disappears.
    paths.ergebnisse.mkdir(parents=True, exist_ok=True)
    (paths.ergebnisse / "pilotstichprobe.csv").write_text(
        "segment_id\n1\n", encoding="utf-8"
    )
    at2 = AppTest.from_function(
        _dashboard_driver, default_timeout=30, args=(str(paths.root),)
    )
    at2.run()
    assert not at2.exception
    infos2 = [i.value for i in at2.info]
    assert t("ui.dashboard.code.pilot_hinweis") not in infos2, infos2


def test_review_card_shows_status_and_nav(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    captions = [c.value for c in at.caption]
    # No human codings yet → status reports 0 codings by 0 coders.
    assert t("ui.dashboard.review.status", n=0, k=0) in captions, captions
    # Nav affordance to the blind-coding page. Rendered standalone (outside
    # app.py's st.navigation), the review card falls back to the affordance
    # label plus the sidebar entry name.
    assert t("ui.dashboard.review.zur_seite") in captions, captions
    infos = [i.value for i in at.info]
    assert t("ui.pages.review") in infos, infos


def _seed_human_and_shadow_pvs(paths) -> tuple[int, int]:
    """Seed human codings under the MAIN pv, plus two higher-id shadow pvs that
    hold only LLM codings: a paraphrase pv (different template_text, like the
    stability module) and a permuted-pilot pv (same template_text, different
    codebook). Returns the expected (n_codings, n_coders) for the review card.
    """
    db = Database(paths.db)
    db.init_schema()
    try:
        codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
        main_pv = workflow.ensure_prompt_version(db, codebuch_raw)
        seg_ids = [int(r["id"]) for r in db.iter_segments()]

        def _code(coder_id, pv, seg_id, value):
            run_id = db.create_run(coder_id=coder_id, prompt_version_id=pv)
            db.finish_run(run_id, status="ok", stats={})
            db.insert_coding(
                segment_id=seg_id, coder_id=coder_id, run_id=run_id,
                prompt_version_id=pv, variable="haltung", value=value,
                quotes=[], rationale=None, raw_response="", valid=True,
                error=None, repeat_index=0,
            )

        # Two human coders under the main pv: anna (2 codings) + bob (1 coding).
        anna = db.get_or_create_coder(type="human", name="anna")
        bob = db.get_or_create_coder(type="human", name="bob")
        _code(anna, main_pv, seg_ids[0], "1")
        _code(anna, main_pv, seg_ids[1], "1")
        _code(bob, main_pv, seg_ids[0], "0")

        # Higher-id shadow pvs (created AFTER the main pv → larger ids), each with
        # an LLM coding only. Unfiltered latest_prompt_version_id() would return
        # one of these and make the review card report zero human progress.
        para_pv = db.get_or_create_prompt_version(
            hash="paraphrase-shadow", template_text="different scaffold text",
            codebook_yaml=codebuch_raw,
        )
        pilot_pv = db.get_or_create_prompt_version(
            hash="permuted-pilot-shadow", template_text=render_template_text(),
            codebook_yaml=codebuch_raw + "\n# permuted category order\n",
        )
        llm = db.get_or_create_coder(type="llm", name="mock-a")
        _code(llm, para_pv, seg_ids[0], "0")
        _code(llm, pilot_pv, seg_ids[0], "0")

        assert db.latest_prompt_version_id() > main_pv  # a shadow pv is newest
        return 3, 2
    finally:
        db.close()


def test_review_card_counts_human_codings_despite_shadow_pvs(tmp_path, monkeypatch):
    """F06: the review card reports human progress under the pv the ANALYSIS uses
    (active codebook hash), not the unfiltered latest — so a stability paraphrase
    pv or a permuted-pilot pv (both higher id) must not make it report 0/0."""
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)
    n_expected, k_expected = _seed_human_and_shadow_pvs(paths)

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    captions = [c.value for c in at.caption]
    assert (
        t("ui.dashboard.review.status", n=n_expected, k=k_expected) in captions
    ), captions
    # The regression symptom (zero human progress) must not appear.
    assert t("ui.dashboard.review.status", n=0, k=0) not in captions, captions


def test_mock_coding_run_writes_codings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=60, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    _run_mock_coding(at)
    assert not at.exception

    # The background thread wrote codings (20 segments × 2 variables × 2 coders).
    db = Database(paths.db)
    db.init_schema()
    try:
        assert db.count_codings() > 0
    finally:
        db.close()

    # The success line from the finished run is shown on the main thread.
    assert any(t("ui.dashboard.card_code.done") in s.value for s in at.success)


def test_analysis_card_writes_files_and_renders_table(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=60, args=(str(paths.root),)
    )
    at.run()

    # Codings must exist before analysis can compute reliability.
    _run_mock_coding(at)
    assert not at.exception

    _by_key(at.button, "dash_analyze_run").set_value(True)
    at.run()
    assert not at.exception

    # Result files written under ergebnisse/.
    assert (paths.ergebnisse / "reliabilitaet.json").exists()
    assert (paths.ergebnisse / "datensatz.csv").exists()

    # An alpha table rendered with the §6.12 column labels.
    alpha_col = t("ui.dashboard.card_analyze.col_alpha")
    variable_col = t("ui.dashboard.card_analyze.col_variable")
    assert any(
        alpha_col in list(el.value.columns) and variable_col in list(el.value.columns)
        for el in at.dataframe
    )
    assert any(t("ui.dashboard.card_analyze.done") in s.value for s in at.success)


# --------------------------------------------------------------------------- #
# M4 — relevance filter card (only rendered when the filter is active)
# --------------------------------------------------------------------------- #
def test_filter_card_absent_when_filter_inactive(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)  # filter off by default

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    subheaders = [s.value for s in at.subheader]
    assert t("ui.dashboard.card_filter.title") not in subheaders
    # The minimal path keeps exactly the five M3 cards.
    for key in (
        "ui.dashboard.card_import.title",
        "ui.dashboard.card_segment.title",
        "ui.dashboard.card_code.title",
        "ui.dashboard.card_review.title",
        "ui.dashboard.card_analyze.title",
    ):
        assert t(key) in subheaders


def test_filter_card_visible_and_status_when_active(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_filter_project(tmp_path)

    at = AppTest.from_function(
        _dashboard_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    subheaders = [s.value for s in at.subheader]
    assert t("ui.dashboard.card_filter.title") in subheaders
    # 20 segments, none decided yet → status reports all undecided.
    captions = [c.value for c in at.caption]
    assert (
        t("ui.dashboard.card_filter.status", relevant=0, irrelevant=0, offen=20)
        in captions
    ), captions


def test_filter_card_mock_run_decides_segments_and_shows_done(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_filter_project(tmp_path)

    # Generous script timeout: the whole poll loop runs inside one .run(), and
    # full-suite CPU contention must not shut the runner down mid-poll.
    at = AppTest.from_function(
        _dashboard_driver, default_timeout=120, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    # Toggle the mock filter and start; the poll loop runs inside .run().
    _by_key(at.checkbox, "dash_filter_mock").set_value(True)
    _by_key(at.button, "dash_filter_start").set_value(True)
    at.run()
    assert not at.exception

    # Synchronize with the daemon worker via a deadline loop on the DB (the
    # script run normally joins the thread, but under heavy load it can end
    # while the worker is still writing) — then assert every segment is decided.
    counts = _wait_for_filter_done(paths, timeout=60.0)
    assert counts["offen"] == 0, counts

    expected = t(
        "ui.dashboard.card_filter.done",
        n_relevant=counts["relevant"],
        n_irrelevant=counts["irrelevant"],
    )
    successes = [s.value for s in at.success]
    if expected not in successes:
        # Benign race only: the script run ended with the thread bag still in
        # session state. One more run resumes the poll branch (the worker is
        # provably finished now) and renders the outcome. Anything else — e.g.
        # a worker error shown via st.error — must fail loudly below.
        assert "filter_run" in at.session_state, (
            successes,
            [e.value for e in at.error],
        )
        at.run()
        assert not at.exception
        successes = [s.value for s in at.success]
    assert expected in successes, (successes, [e.value for e in at.error])


# --------------------------------------------------------------------------- #
# F20 — a background run bag from another project must not surface here
# --------------------------------------------------------------------------- #
def test_code_run_from_other_project_is_ignored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)  # 20 segments, two mock models
    foreign_db = str(tmp_path / "projekte" / "other" / "projekt.db")

    at = AppTest.from_function(
        _dashboard_foreign_run_driver,
        default_timeout=30,
        args=(str(paths.root), "code_run", foreign_db, "MODEL_FROM_A"),
    )
    at.run()
    assert not at.exception

    # B's coding card shows the start/resume button (fell through the guard),
    # never A's per-model progress caption.
    assert _by_key(at.button, "dash_code_start") is not None
    rendered = " ".join(c.value for c in at.caption) + " ".join(
        m.value for m in at.markdown
    )
    assert "MODEL_FROM_A" not in rendered
    # The foreign bag is left intact so A's own dashboard can resume polling.
    assert at.session_state["code_run"]["project"] == foreign_db


def test_filter_run_from_other_project_is_ignored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _prepare_filter_project(tmp_path)  # relevance filter active
    foreign_db = str(tmp_path / "projekte" / "other" / "projekt.db")

    at = AppTest.from_function(
        _dashboard_foreign_run_driver,
        default_timeout=30,
        args=(str(paths.root), "filter_run", foreign_db, "MODEL_FROM_A"),
    )
    at.run()
    assert not at.exception

    assert _by_key(at.button, "dash_filter_start") is not None
    assert at.session_state["filter_run"]["project"] == foreign_db


def test_settings_tab_save_writes_config(tmp_path, monkeypatch):
    # Depends on the sibling-owned forms module; skip until it lands.
    pytest.importorskip("kodiak.ui.forms")

    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path, seed=False)

    at = AppTest.from_function(
        _settings_driver, default_timeout=30, args=(str(paths.root),)
    )
    at.run()
    assert not at.exception

    # The project (step 1) tab is first; change its description and save.
    label = t("ui.wizard.step1.beschreibung")
    inputs = [w for w in at.text_input if w.label == label]
    if not inputs:
        inputs = [w for w in at.text_area if w.label == label]
    assert inputs, f"no beschreibung input labelled {label!r}"
    inputs[0].set_value("changed via settings")

    save_buttons = [b for b in at.button if b.label == t("ui.common.save")]
    assert save_buttons, "no Save button rendered"
    save_buttons[0].set_value(True)
    at.run()
    assert not at.exception

    # config.yaml on disk reflects the change.
    from kodiak.config import load_config

    reloaded = load_config(paths.config_yaml)
    assert reloaded.projekt.beschreibung == "changed via settings"
    assert any(s.value == t("ui.common.saved") for s in at.success)
