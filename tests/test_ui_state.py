"""Unit tests for kodiak.ui.state — the pure-python parts (no AppTest).

Covered: project discovery, the UI-only state file round-trip (incl. corrupt
file), ``.env`` key writing (create/replace/append + os.environ side effect),
and the ``apply_language`` precedence rule. The app-level boot test lives in
Wave 4's tests/test_app.py.
"""

from __future__ import annotations

import os

import pytest

from kodiak.config import Config, ProjektConfig, project_paths
from kodiak.i18n import get_language, set_language
from kodiak.ui import state


@pytest.fixture(autouse=True)
def _reset_language():
    """Keep the global i18n language from leaking between tests."""
    set_language("en")
    yield
    set_language("en")


# --------------------------------------------------------------------------- #
# list_projects
# --------------------------------------------------------------------------- #
def test_list_projects_detects_markers_and_sorts(tmp_path):
    base = tmp_path / "projekte"
    (base / "beta").mkdir(parents=True)
    (base / "beta" / "config.yaml").write_text("x", encoding="utf-8")
    (base / "alpha").mkdir()
    (base / "alpha" / "projekt.db").write_text("", encoding="utf-8")
    # A directory without either marker is ignored.
    (base / "empty").mkdir()
    # A plain file (not a directory) is ignored.
    (base / "note.txt").write_text("", encoding="utf-8")

    assert state.list_projects(cwd=tmp_path) == ["alpha", "beta"]


def test_list_projects_missing_base_dir(tmp_path):
    # No projekte/ directory at all.
    assert state.list_projects(cwd=tmp_path) == []


def test_list_projects_empty_base_dir(tmp_path):
    (tmp_path / "projekte").mkdir()
    assert state.list_projects(cwd=tmp_path) == []


# --------------------------------------------------------------------------- #
# ui_state round-trip
# --------------------------------------------------------------------------- #
def test_ui_state_missing_returns_empty(tmp_path):
    paths = project_paths(tmp_path)
    assert state.ui_state_load(paths) == {}


def test_ui_state_round_trip_and_merge(tmp_path):
    paths = project_paths(tmp_path)
    state.ui_state_save(paths, wizard_step=2)
    assert state.ui_state_load(paths) == {"wizard_step": 2}

    # A second save merges rather than replaces.
    state.ui_state_save(paths, wizard_done=True)
    assert state.ui_state_load(paths) == {"wizard_step": 2, "wizard_done": True}

    # An update to an existing key overwrites just that key.
    state.ui_state_save(paths, wizard_step=5)
    assert state.ui_state_load(paths) == {"wizard_step": 5, "wizard_done": True}


def test_ui_state_corrupt_file_returns_empty(tmp_path):
    paths = project_paths(tmp_path)
    (tmp_path / ".ui_state.json").write_text("{not valid json", encoding="utf-8")
    assert state.ui_state_load(paths) == {}


def test_ui_state_non_object_json_returns_empty(tmp_path):
    paths = project_paths(tmp_path)
    (tmp_path / ".ui_state.json").write_text("[1, 2, 3]", encoding="utf-8")
    assert state.ui_state_load(paths) == {}


# --------------------------------------------------------------------------- #
# write_env_key
# --------------------------------------------------------------------------- #
_ENV_VAR = "KODIAK_TEST_ENV_KEY"


@pytest.fixture
def _clean_env():
    """Remove the test env var before and after so os.environ stays clean."""
    os.environ.pop(_ENV_VAR, None)
    yield
    os.environ.pop(_ENV_VAR, None)


def test_write_env_key_creates_file(tmp_path, _clean_env):
    env_path = tmp_path / ".env"
    state.write_env_key(env_path, _ENV_VAR, "secret1")

    assert env_path.read_text(encoding="utf-8") == f"{_ENV_VAR}=secret1\n"
    assert os.environ[_ENV_VAR] == "secret1"


def test_write_env_key_replaces_existing_line(tmp_path, _clean_env):
    env_path = tmp_path / ".env"
    env_path.write_text(f"OTHER=keep\n{_ENV_VAR}=old\nTRAIL=1\n", encoding="utf-8")

    state.write_env_key(env_path, _ENV_VAR, "new")

    assert env_path.read_text(encoding="utf-8") == (
        f"OTHER=keep\n{_ENV_VAR}=new\nTRAIL=1\n"
    )
    assert os.environ[_ENV_VAR] == "new"


def test_write_env_key_appends_when_absent(tmp_path, _clean_env):
    env_path = tmp_path / ".env"
    env_path.write_text("OTHER=keep\n", encoding="utf-8")

    state.write_env_key(env_path, _ENV_VAR, "added")

    assert env_path.read_text(encoding="utf-8") == (
        f"OTHER=keep\n{_ENV_VAR}=added\n"
    )
    assert os.environ[_ENV_VAR] == "added"


def test_write_env_key_ignores_comment_lines(tmp_path, _clean_env):
    env_path = tmp_path / ".env"
    env_path.write_text(f"# {_ENV_VAR}=commented\n", encoding="utf-8")

    state.write_env_key(env_path, _ENV_VAR, "real")

    # The comment stays; a real assignment is appended.
    assert env_path.read_text(encoding="utf-8") == (
        f"# {_ENV_VAR}=commented\n{_ENV_VAR}=real\n"
    )


# --------------------------------------------------------------------------- #
# apply_language precedence (session injected via monkeypatching _session)
# --------------------------------------------------------------------------- #
def _use_session(monkeypatch, session: dict) -> None:
    """Make state._session() return the given plain dict."""
    monkeypatch.setattr(state, "_session", lambda: session)


def _cfg(sprache: str) -> Config:
    return Config(projekt=ProjektConfig(name="p"), sprache=sprache)


def test_apply_language_defaults_to_en(monkeypatch):
    _use_session(monkeypatch, {})
    state.apply_language(None)
    assert get_language() == "en"


def test_apply_language_uses_config_when_no_override(monkeypatch):
    _use_session(monkeypatch, {})
    state.apply_language(_cfg("de"))
    assert get_language() == "de"


def test_apply_language_override_honoured_without_project(monkeypatch):
    _use_session(monkeypatch, {"sprache_override": "de"})
    state.apply_language(None)
    assert get_language() == "de"


def test_apply_language_override_wins_over_config_without_project(monkeypatch):
    # Override beats a supplied config as long as no project is open.
    _use_session(monkeypatch, {"sprache_override": "en"})
    state.apply_language(_cfg("de"))
    assert get_language() == "en"


def test_apply_language_override_ignored_when_project_open(monkeypatch):
    # With a project open the override is ignored and config.sprache wins.
    _use_session(monkeypatch, {"sprache_override": "de", "projekt": "p"})
    state.apply_language(_cfg("en"))
    assert get_language() == "en"


def test_apply_language_project_open_no_config_defaults_en(monkeypatch):
    _use_session(monkeypatch, {"sprache_override": "de", "projekt": "p"})
    state.apply_language(None)
    assert get_language() == "en"


# --------------------------------------------------------------------------- #
# Project-switch state clearing (F01) — session injected via _session
# --------------------------------------------------------------------------- #
def test_clear_project_state_drops_scoped_keys_preserves_session_scoped(monkeypatch):
    sentinel_pilot = object()
    sentinel_adv = object()
    session = {
        "projekt": "A",
        # dropped: form / position / paraphrase / result state
        "wiz_mdl__struct": {"x": 1},
        "settings_mdl__m__1__name": "alpha",
        "review_pos": 3,
        "review_comment_5": "note",
        "adv_stab_para_0": "text",
        "pilot_result": sentinel_pilot,
        "adv_stab_result": sentinel_adv,
        # preserved: session-scoped flags + project-tagged run bags
        "labels_gesehen": True,
        "sprache_override": "de",
        "ui_language_switcher": "de",
        "code_run": {"project": "/A/projekt.db"},
        "filter_run": {"project": "/A/projekt.db"},
    }
    _use_session(monkeypatch, session)
    state.clear_project_state()

    for dropped in (
        "wiz_mdl__struct", "settings_mdl__m__1__name", "review_pos",
        "review_comment_5", "adv_stab_para_0", "pilot_result", "adv_stab_result",
    ):
        assert dropped not in session
    # Deliberately preserved.
    assert session["labels_gesehen"] is True
    assert session["sprache_override"] == "de"
    assert session["ui_language_switcher"] == "de"
    assert session["code_run"] == {"project": "/A/projekt.db"}
    assert session["filter_run"] == {"project": "/A/projekt.db"}
    assert session["projekt"] == "A"


def test_set_project_clears_only_on_actual_change(monkeypatch):
    session = {"projekt": "A", "wiz_x": 1, "settings_y": 2}
    _use_session(monkeypatch, session)

    state.set_project("A")  # no change -> keep form state
    assert session["wiz_x"] == 1
    assert session["settings_y"] == 2

    state.set_project("B")  # real switch -> clear form state
    assert "wiz_x" not in session
    assert "settings_y" not in session
    assert session["projekt"] == "B"


# --------------------------------------------------------------------------- #
# Blindness flag (session injected via monkeypatching _session)
# --------------------------------------------------------------------------- #
def test_labels_were_seen_defaults_false(monkeypatch):
    _use_session(monkeypatch, {})
    assert state.labels_were_seen() is False


def test_mark_labels_seen_sets_flag(monkeypatch):
    session: dict = {}
    _use_session(monkeypatch, session)
    assert state.labels_were_seen() is False

    state.mark_labels_seen()

    assert state.labels_were_seen() is True
    assert session[state._LABELS_KEY] is True


def test_labels_flag_is_session_scoped(monkeypatch):
    # The flag lives in the session dict; a fresh session does not carry it.
    session_a: dict = {}
    _use_session(monkeypatch, session_a)
    state.mark_labels_seen()
    assert state.labels_were_seen() is True

    session_b: dict = {}
    _use_session(monkeypatch, session_b)
    assert state.labels_were_seen() is False
