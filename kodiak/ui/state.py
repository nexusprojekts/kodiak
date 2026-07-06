"""Session, project and persistence helpers for the Streamlit UI (M2).

This module is the single place where the UI reaches into ``st.session_state``,
opens the project database (cached per DB path), and reads/writes the small
UI-only state file (``<project>/.ui_state.json``). It also owns the language
switcher and the language-resolution rule described in M2_CONTRACT §0/§5.2.

Testability
-----------
The pure-python helpers ``list_projects``, ``ui_state_load``, ``ui_state_save``
and ``write_env_key`` never touch ``st.session_state`` and are unit-tested
directly. Session access goes through the tiny ``_session()`` indirection so
``apply_language`` (whose precedence is the interesting bit) can be tested by
monkeypatching ``state._session`` to return a plain dict — no running Streamlit
session required. ``get_db`` is the only decorated function (``st.cache_resource``);
everything else is a plain module function.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import streamlit as st

from kodiak.config import (
    Codebuch,
    Config,
    KodiakError,
    ProjectPaths,
    load_codebuch,
    load_config,
    project_paths,
    resolve_project_dir,
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import SUPPORTED_LANGUAGES, get_language, set_language, t

# Session key holding the currently selected project name (or ``None``).
_PROJEKT_KEY = "projekt"
# Session key holding a language override chosen while no project is open.
_SPRACHE_OVERRIDE_KEY = "sprache_override"
# Session flag: this session has revealed LLM labels (pilot/results pages). The
# blind-coding page surfaces it as a blindness warning (M3_CONTRACT §7.1).
_LABELS_KEY = "labels_gesehen"
# Name of the UI-only state file inside a project folder.
_UI_STATE_FILE = ".ui_state.json"
# Default UI language when nothing else applies (mirrors the i18n default).
DEFAULT_UI_LANGUAGE = "en"


# --------------------------------------------------------------------------- #
# Session access (single indirection point — see module docstring)
# --------------------------------------------------------------------------- #
def _session() -> Any:
    """Return the Streamlit session-state mapping.

    Wrapped in a function so tests can monkeypatch it with a plain dict; every
    session read/write in this module goes through here.
    """
    return st.session_state


# --------------------------------------------------------------------------- #
# Blindness flag (session-scoped)
# --------------------------------------------------------------------------- #
def mark_labels_seen() -> None:
    """Record that LLM labels were revealed this session (pilot/results page).

    Consumed by the blind-coding page to warn against blind-coding segments
    whose model labels the user has already seen (M3_CONTRACT §7.1).
    """
    _session()[_LABELS_KEY] = True


def labels_were_seen() -> bool:
    """Return whether LLM labels were revealed in this session (default False)."""
    return bool(_session().get(_LABELS_KEY, False))


# --------------------------------------------------------------------------- #
# Project discovery & selection
# --------------------------------------------------------------------------- #
def list_projects(cwd: Path | None = None) -> list[str]:
    """Return the sorted names of projects under ``<cwd>/projekte``.

    A directory counts as a project when it contains a ``config.yaml`` or a
    ``projekt.db``. Returns ``[]`` when the ``projekte`` base directory does not
    exist. Pure python (no session access) so it is directly unit-testable.
    """
    base = (cwd or Path.cwd()) / "projekte"
    if not base.is_dir():
        return []
    names: list[str] = []
    for entry in base.iterdir():
        if not entry.is_dir():
            continue
        if (entry / "config.yaml").exists() or (entry / "projekt.db").exists():
            names.append(entry.name)
    return sorted(names)


# Session-key prefixes owned by the section forms (wizard "wiz_", settings
# "settings_"), the blind-coding page ("review_") and the advanced-page
# paraphrase editors ("adv_stab_para_"). Struct/widget keys under these are
# namespaced only by these constants, never by project, so they must be dropped
# on a project switch — otherwise a form shows (and can save) the previously
# open project's data into the new one (config corruption).
_PROJECT_SCOPED_PREFIXES = ("wiz_", "settings_", "review_", "adv_stab_para_")
# Finished per-project page results (not the live run bags, which are project-
# tagged and guarded where they are read, so a background run survives a switch).
_PROJECT_SCOPED_KEYS = ("pilot_result", "adv_stab_result")


def clear_project_state() -> None:
    """Drop all project-scoped session state (forms, positions, page results).

    Called whenever the active project changes (a real switch or the "new
    project" sentinel) so no form draft, card position, review comment or page
    result bleeds from the previously open project into the next one. The
    session-scoped ``labels_gesehen`` blindness flag and the ``sprache_override``
    language choice are deliberately preserved (M3 / ENTSCHEIDUNGEN 2026-07-06),
    as are the project-tagged background run bags (``code_run`` etc.).
    """
    session = _session()
    stale = [
        k
        for k in list(session)
        if str(k).startswith(_PROJECT_SCOPED_PREFIXES) or k in _PROJECT_SCOPED_KEYS
    ]
    for k in stale:
        del session[k]


def set_project(name: str) -> None:
    """Select ``name`` as the active project (stored in the session).

    When the selection actually changes, all project-scoped session state is
    cleared first (see :func:`clear_project_state`) so no form/position/result
    from the previously open project bleeds into the newly selected one.
    """
    session = _session()
    if session.get(_PROJEKT_KEY) != name:
        clear_project_state()
    session[_PROJEKT_KEY] = name


def get_paths(cwd: Path | None = None) -> ProjectPaths | None:
    """Resolve the ``ProjectPaths`` of the active project, or ``None``.

    Reads the selected project name from the session; a missing/empty selection
    yields ``None`` (the "no project open" state that routes to the landing).
    """
    name = _session().get(_PROJEKT_KEY)
    if not name:
        return None
    root = resolve_project_dir(name, cwd=cwd)
    return project_paths(root)


# --------------------------------------------------------------------------- #
# Safe config / codebook loading (never raises)
# --------------------------------------------------------------------------- #
def load_config_safe(paths: ProjectPaths) -> tuple[Config | None, str | None]:
    """Load ``config.yaml``; return ``(config, None)`` or ``(None, message)``.

    A missing or invalid file counts as an error tuple — this never raises, so
    the UI can render the message and keep working (a fresh project has no
    config yet).
    """
    try:
        return load_config(paths.config_yaml), None
    except KodiakError as exc:
        return None, str(exc)


def load_codebuch_safe(paths: ProjectPaths) -> tuple[Codebuch | None, str | None]:
    """Load ``codebuch.yaml``; return ``(codebuch, None)`` or ``(None, message)``."""
    try:
        return load_codebuch(paths.codebuch_yaml), None
    except KodiakError as exc:
        return None, str(exc)


# --------------------------------------------------------------------------- #
# Database (cached per DB path)
# --------------------------------------------------------------------------- #
@st.cache_resource
def _open_db_cached(db_path: str) -> Database:
    """Open the project database (creating parents) and ensure the schema.

    Mirrors ``cli._open_db``. Cached by the DB path string so each project keeps
    a single shared connection across reruns (Streamlit's ``cache_resource``
    contract).
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(path)
    db.init_schema()
    return db


def get_db(paths: ProjectPaths) -> Database:
    """Return the cached ``Database`` for ``paths`` (keyed by ``str(paths.db)``)."""
    return _open_db_cached(str(paths.db))


# --------------------------------------------------------------------------- #
# UI-only state file (<project>/.ui_state.json)
# --------------------------------------------------------------------------- #
def _ui_state_path(paths: ProjectPaths) -> Path:
    return paths.root / _UI_STATE_FILE


def ui_state_load(paths: ProjectPaths) -> dict:
    """Load the UI-only state dict; return ``{}`` when absent or corrupt.

    Keys used by the UI: ``wizard_step`` (int, 1–7) and ``wizard_done`` (bool).
    Pure python — safe to call before any Streamlit session exists.
    """
    path = _ui_state_path(paths)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def ui_state_save(paths: ProjectPaths, **updates: Any) -> None:
    """Merge ``updates`` into the UI-only state file and write it (UTF-8)."""
    state = ui_state_load(paths)
    state.update(updates)
    path = _ui_state_path(paths)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# --------------------------------------------------------------------------- #
# .env key writing (no dotenv dependency required)
# --------------------------------------------------------------------------- #
def write_env_key(env_path: Path, name: str, value: str) -> None:
    """Set ``name=value`` in the ``.env`` file at ``env_path`` and in the process.

    Creates the file if missing; replaces the first existing ``NAME=...`` line,
    otherwise appends. Comment lines (``# NAME=...``) are never matched. Also
    updates ``os.environ[name]`` so a freshly entered key is usable immediately
    (e.g. for a connection test) without a restart. Plain text; no dotenv
    dependency needed.
    """
    env_path = Path(env_path)
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    else:
        env_path.parent.mkdir(parents=True, exist_ok=True)
        lines = []

    new_line = f"{name}={value}"
    replaced = False
    for i, line in enumerate(lines):
        if line.split("=", 1)[0].strip() == name:
            lines[i] = new_line
            replaced = True
            break
    if not replaced:
        lines.append(new_line)

    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[name] = value


# --------------------------------------------------------------------------- #
# Language resolution & switcher
# --------------------------------------------------------------------------- #
def apply_language(config: Config | None) -> None:
    """Set the active UI language following the M2_CONTRACT §0 precedence.

    Order: a session override (only honoured while no project is open) →
    ``config.sprache`` when a config is given → ``"en"``.
    """
    session = _session()
    override = session.get(_SPRACHE_OVERRIDE_KEY)
    project_open = bool(session.get(_PROJEKT_KEY))
    if override and not project_open:
        set_language(override)
    elif config is not None:
        set_language(config.sprache)
    else:
        set_language(DEFAULT_UI_LANGUAGE)


def language_switcher(paths: ProjectPaths | None, config: Config | None) -> None:
    """Render the sidebar language selectbox and persist a *genuine* change.

    With an open project a user-driven change is persisted to ``config.sprache``
    via ``save_config`` (config keys stay stable — only the language flips);
    without a project the choice is remembered as a session override. Either way
    the active language is set and Streamlit reruns so the UI re-renders.

    The widget is seeded before rendering to the language ``apply_language`` just
    resolved, so opening or switching projects never leaves a stale keyed value
    that would look like a user change and silently rewrite the newly opened
    project's ``config.sprache``. Persistence lives in an ``on_change`` callback,
    which fires only on a real user interaction (programmatic session-state
    assignment does not trigger it).
    """
    options = list(SUPPORTED_LANGUAGES)
    labels = {
        "en": t("ui.common.lang_en"),
        "de": t("ui.common.lang_de"),
    }
    session = _session()
    current = get_language()
    # Seed the widget to the resolved language when they diverge (project open/
    # switch) so the keyed value never masquerades as a user change.
    if session.get("ui_language_switcher") != current:
        session["ui_language_switcher"] = current

    def _on_change() -> None:
        choice = _session().get("ui_language_switcher")
        if not choice or choice == get_language():
            return
        if paths is not None and config is not None:
            save_config(
                config.model_copy(update={"sprache": choice}), paths.config_yaml
            )
        else:
            _session()[_SPRACHE_OVERRIDE_KEY] = choice
        set_language(choice)

    st.sidebar.selectbox(
        t("ui.common.language"),
        options,
        format_func=lambda code: labels.get(code, code),
        key="ui_language_switcher",
        on_change=_on_change,
    )
