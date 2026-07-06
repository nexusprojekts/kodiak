"""End-to-end AppTest coverage for the Streamlit entry point ``app.py``.

These are the milestone acceptance tests for the UI shell (M2_CONTRACT §7,
"tests/test_app.py" row): the whole app — sidebar, language resolution and the
``st.navigation`` routing — boots through ``streamlit.testing.v1.AppTest`` from
the real ``app.py`` file, both with no project (landing/wizard default) and with
a prepared, wizard-completed project (dashboard default).

The project fixture is built programmatically (``init_project`` + ``save_config``
with a minimal, valid mock-only config plus the ``examples/`` codebook and CSV),
so the tests are deterministic and offline. Language is pinned to EN by the
autouse conftest fixture, so assertions use the English reference strings via
``t()``. Each test uses its own ``tmp_path`` cwd (``monkeypatch.chdir``) and a
fresh session, so the two tests are fully independent.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from streamlit.testing.v1 import AppTest

from kodiak.config import (
    Config,
    ImportConfig,
    ModellConfig,
    ProjektConfig,
    init_project,
    save_config,
)
from kodiak.i18n import t

# Resolve repo-root paths from this test file's location (robust to the cwd,
# which the tests deliberately change via ``monkeypatch.chdir``).
_REPO_ROOT = Path(__file__).resolve().parents[1]
_APP = _REPO_ROOT / "app.py"
_EXAMPLES = _REPO_ROOT / "examples"


def _prepare_project(tmp_path: Path, *, name: str = "beispiel"):
    """Create a wizard-completed project (config + codebook + data) under tmp.

    Mirrors the wizard's end state: a valid ``config.yaml`` with one mock model
    and ``generic_csv`` import params pointing at a copied example CSV, the
    example codebook, and a ``.ui_state.json`` marking the wizard as done. No
    corpus is imported — the dashboard opens onto zero counts, which is enough
    for the routing/boot assertions here.
    """
    root = tmp_path / "projekte" / name
    paths = init_project(str(root))

    shutil.copy(_EXAMPLES / "beispiel_daten.csv", paths.eingang / "beispiel_daten.csv")
    shutil.copy(_EXAMPLES / "beispiel_codebuch.yaml", paths.codebuch_yaml)

    config = Config(
        sprache="en",
        projekt=ProjektConfig(name=name, beschreibung="fixture project"),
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
    )
    save_config(config, paths.config_yaml)

    # UI-only state file: mark the setup wizard as finished so app.py routes to
    # the dashboard as the default page (app.py §5.1 routing).
    (paths.root / ".ui_state.json").write_text(
        json.dumps({"wizard_done": True, "wizard_step": 7}), encoding="utf-8"
    )
    return paths


def test_boot_no_project_shows_landing(tmp_path, monkeypatch):
    """With an empty cwd (no project) the app boots and renders the landing."""
    monkeypatch.chdir(tmp_path)

    at = AppTest.from_file(str(_APP), default_timeout=30)
    at.run()

    assert not at.exception
    # The wizard landing is the default page: its title and intro render.
    titles = [el.value for el in at.title]
    assert any(t("ui.landing.title") in value for value in titles), titles
    intro_fragment = "codes large text corpora"
    assert any(intro_fragment in el.value for el in at.markdown), (
        "landing intro not rendered"
    )


def test_boot_prepared_project_shows_dashboard(tmp_path, monkeypatch):
    """A wizard-completed project, once selected, boots onto the dashboard."""
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_file(str(_APP), default_timeout=30)
    at.run()
    assert not at.exception

    # Select the project in the sidebar picker (the first sidebar selectbox);
    # this activates it and — since the wizard is done — routes to the dashboard.
    at.sidebar.selectbox[0].select(paths.root.name).run()
    assert not at.exception

    # The dashboard renders: its title plus the first workflow card's title.
    titles = [el.value for el in at.title]
    assert any(t("ui.dashboard.title") in value for value in titles), titles
    subheaders = [s.value for s in at.subheader]
    assert t("ui.dashboard.card_import.title") in subheaders, subheaders


def test_boot_registers_m3_pages(tmp_path, monkeypatch):
    """An open, wizard-done project registers all six pages with §9.4 titles."""
    monkeypatch.chdir(tmp_path)
    paths = _prepare_project(tmp_path)

    at = AppTest.from_file(str(_APP), default_timeout=30)
    at.run()
    assert not at.exception

    at.sidebar.selectbox[0].select(paths.root.name).run()
    assert not at.exception

    # app.py publishes the active navigation's page objects; with a project open
    # that is dashboard, pilot, review, results, advanced, wizard, settings (the
    # wizard stays reachable after setup — M2 §5.1: only the ordering flips; the
    # M5 "advanced" page sits after results, before wizard).
    nav = at.session_state["nav_pages"]
    assert set(nav) == {
        "dashboard", "pilot", "review", "results", "advanced", "wizard", "settings"
    }, set(nav)
    assert nav["pilot"].title == t("ui.pages.pilot")
    assert nav["review"].title == t("ui.pages.review")
    assert nav["results"].title == t("ui.pages.results")
    assert nav["advanced"].title == t("ui.sidebar.nav_advanced")
    assert nav["wizard"].title == t("ui.sidebar.nav_wizard")

    # The default page (dashboard) rendered without importing the Wave-3 page
    # modules (kodiak.ui.pilot/review/results), which do not exist yet.
    titles = [el.value for el in at.title]
    assert any(t("ui.dashboard.title") in value for value in titles), titles
