"""AppTest regressions for cross-project state leaks (F01) and the language
switcher rewriting a project's config on switch (F03).

Both bugs only surface when *two* projects are open in one session, which no
other UI test exercises. The settings-page test drives the real
``kodiak.ui.settings`` render through a tiny driver that routes project changes
through ``state.set_project`` (the production switch path); the language tests
boot the real ``app.py`` and drive the sidebar selectboxes. Language is pinned
to EN by the autouse conftest fixture.
"""

from __future__ import annotations

import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from kodiak import config as cfgmod
from kodiak.config import load_config

_REPO_ROOT = Path(__file__).resolve().parents[1]
_APP = _REPO_ROOT / "app.py"

_CODEBUCH = (
    "kontext: x\n"
    "variablen:\n"
    "  - name: haltung\n"
    "    typ: nominal\n"
    "    kategorien: [a, b]\n"
)


def _prepare(name: str, *, model: str, sprache: str):
    """Create a wizard-done project (config + codebook) in the current cwd."""
    paths = cfgmod.init_project(str(Path("projekte") / name))
    paths.codebuch_yaml.write_text(_CODEBUCH, encoding="utf-8")
    cfg = cfgmod.Config(
        sprache=sprache,
        projekt=cfgmod.ProjektConfig(name=name),
        modelle=[cfgmod.ModellConfig(name=model, provider="mock")],
    )
    cfgmod.save_config(cfg, paths.config_yaml)
    (paths.root / ".ui_state.json").write_text(
        json.dumps({"wizard_done": True, "wizard_step": 7}), encoding="utf-8"
    )
    return paths


def _proj(at):
    try:
        return at.session_state["projekt"]
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# F01 — switching projects must not carry one project's form data into another
# --------------------------------------------------------------------------- #
def _settings_switch_driver():
    import streamlit as st

    from kodiak.ui import settings, state

    target = st.session_state.get("_target", "alpha")
    state.set_project(target)
    paths = state.get_paths()
    if paths is not None:
        settings.render(paths)


def test_settings_switch_project_no_config_corruption(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths_a = _prepare("alpha", model="alpha-model", sprache="de")
    paths_b = _prepare("bravo", model="beta-model", sprache="en")

    at = AppTest.from_function(_settings_switch_driver, default_timeout=30)
    at.run()
    assert not at.exception
    # Settings under A shows A's model.
    assert at.text_input(key="settings_mdl__m__1__name").value == "alpha-model"

    # Switch to B (through the production set_project path).
    at.session_state["_target"] = "bravo"
    at.run()
    assert not at.exception
    # The model form re-initialised from B's config — not A's stale struct.
    assert at.text_input(key="settings_mdl__m__1__name").value == "beta-model"

    # Saving writes B's own model into B's config (never A's alpha-model).
    at.button(key="settings_mdl__submit").click().run()
    assert not at.exception
    assert [m.name for m in load_config(paths_b.config_yaml).modelle] == ["beta-model"]
    # A's config is untouched.
    assert [m.name for m in load_config(paths_a.config_yaml).modelle] == ["alpha-model"]


# --------------------------------------------------------------------------- #
# F03 — the language switcher must not rewrite config.sprache on a switch
# --------------------------------------------------------------------------- #
def _select_project(at, name: str) -> None:
    """Select a project in the sidebar picker (unkeyed id can shift: retry once)."""
    at.sidebar.selectbox[0].select(name).run()
    if _proj(at) != name:
        at.sidebar.selectbox[0].select(name).run()


def test_language_switch_between_projects_keeps_each_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths_a = _prepare("alpha", model="m", sprache="de")
    paths_b = _prepare("bravo", model="m", sprache="en")

    at = AppTest.from_file(str(_APP), default_timeout=30)
    at.run()
    assert not at.exception
    # Fresh (no project): EN landing, switcher shows en.
    assert at.sidebar.selectbox[1].value == "en"

    # (a) Opening A (de) must not rewrite it to the landing's en.
    _select_project(at, "alpha")
    assert _proj(at) == "alpha"
    assert at.sidebar.selectbox[1].value == "de"
    assert load_config(paths_a.config_yaml).sprache == "de"

    # (b) Switching A -> B (en) must not rewrite B to A's de.
    _select_project(at, "bravo")
    assert _proj(at) == "bravo"
    assert at.sidebar.selectbox[1].value == "en"
    assert load_config(paths_b.config_yaml).sprache == "en"

    # (c) A genuine user change on the switcher DOES persist.
    at.sidebar.selectbox[1].select("de").run()
    assert not at.exception
    assert load_config(paths_b.config_yaml).sprache == "de"


def test_language_landing_override_without_project_writes_no_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # A project exists but is not opened; the landing language override must not
    # touch any config on disk.
    paths_a = _prepare("alpha", model="m", sprache="en")

    at = AppTest.from_file(str(_APP), default_timeout=30)
    at.run()
    assert not at.exception

    at.sidebar.selectbox[1].select("de").run()
    assert not at.exception
    assert at.session_state["sprache_override"] == "de"
    # No project was open, so its config is unchanged.
    assert load_config(paths_a.config_yaml).sprache == "en"
