"""Streamlit entry point (M2). Run with: ``streamlit run app.py``.

Wires the sidebar (project picker + language switcher) and the page navigation
(setup wizard, dashboard, and — for an open project — pilot, blind coding and
results, plus settings). Page bodies are imported *lazily* inside their render
functions so this entry point stays importable while the sibling page modules
(``kodiak.ui.wizard`` / ``.dashboard`` / ``.pilot`` / ``.review`` /
``.results`` / ``.settings``) are still being built. See docs/dev/M2_CONTRACT.md
§5.1 and M3_CONTRACT §7.2.
"""

from __future__ import annotations

import streamlit as st
from dotenv import load_dotenv

from kodiak.config import Config, KodiakError, ProjectPaths
from kodiak.i18n import t
from kodiak.ui import state

# --------------------------------------------------------------------------- #
# Page functions — each lazily imports its page module and wraps rendering in a
# KodiakError guard (unexpected exceptions are bugs and may propagate, §5.7).
# When no project is open, the dashboard/settings pages fall back to the
# wizard's landing view so the user always lands somewhere sensible.
# --------------------------------------------------------------------------- #
def _page_wizard() -> None:
    from kodiak.ui import wizard

    try:
        wizard.render(state.get_paths())
    except KodiakError as exc:
        st.error(str(exc))


def _page_dashboard() -> None:
    paths = state.get_paths()
    if paths is None:
        from kodiak.ui import wizard

        wizard.render(None)
        return
    from kodiak.ui import dashboard

    try:
        dashboard.render(paths)
    except KodiakError as exc:
        st.error(str(exc))


def _page_pilot() -> None:
    paths = state.get_paths()
    if paths is None:
        from kodiak.ui import wizard

        wizard.render(None)
        return
    from kodiak.ui import pilot

    try:
        pilot.render(paths)
    except KodiakError as exc:
        st.error(str(exc))


def _page_review() -> None:
    paths = state.get_paths()
    if paths is None:
        from kodiak.ui import wizard

        wizard.render(None)
        return
    from kodiak.ui import review

    try:
        review.render(paths)
    except KodiakError as exc:
        st.error(str(exc))


def _page_results() -> None:
    paths = state.get_paths()
    if paths is None:
        from kodiak.ui import wizard

        wizard.render(None)
        return
    from kodiak.ui import results

    try:
        results.render(paths)
    except KodiakError as exc:
        st.error(str(exc))


def _page_advanced() -> None:
    paths = state.get_paths()
    if paths is None:
        from kodiak.ui import wizard

        wizard.render(None)
        return
    from kodiak.ui import advanced

    try:
        advanced.render(paths)
    except KodiakError as exc:
        st.error(str(exc))


def _page_settings() -> None:
    paths = state.get_paths()
    if paths is None:
        from kodiak.ui import wizard

        wizard.render(None)
        return
    from kodiak.ui import settings

    try:
        settings.render(paths)
    except KodiakError as exc:
        st.error(str(exc))


# --------------------------------------------------------------------------- #
# Sidebar
# --------------------------------------------------------------------------- #
def _render_project_picker() -> None:
    """Render the project selectbox (with a "new project" sentinel entry).

    Selecting the sentinel clears the active project so routing falls back to
    the wizard landing; selecting a name activates that project.
    """
    projects = state.list_projects()
    new_entry = t("ui.sidebar.new_project")
    options = [new_entry] + projects
    current = st.session_state.get("projekt")
    index = options.index(current) if current in projects else 0
    # No widget key: the ``index`` argument then drives the value every rerun,
    # so a programmatic project change (e.g. the wizard creating one) is
    # reflected here instead of being shadowed by stored widget state.
    choice = st.selectbox(t("ui.sidebar.project"), options, index=index)
    if choice == new_entry:
        # Leaving a project for the "new project" sentinel must also drop the
        # previous project's form/position/result state (same as a real switch).
        if st.session_state.get("projekt") is not None:
            state.clear_project_state()
        st.session_state["projekt"] = None
    else:
        state.set_project(choice)


# --------------------------------------------------------------------------- #
# Script body (runs top-to-bottom on every Streamlit rerun)
# --------------------------------------------------------------------------- #
st.set_page_config(page_title="kodiak", layout="wide")
load_dotenv()  # cwd-chain .env (developer environment)

with st.sidebar:
    st.title("kodiak")
    _render_project_picker()

paths: ProjectPaths | None = state.get_paths()
config: Config | None = None
if paths is not None:
    # Project-local secrets take a back seat to anything already in the
    # environment (override=False) so an explicitly exported key still wins.
    load_dotenv(paths.root / ".env", override=False)
    config, _config_error = state.load_config_safe(paths)

state.apply_language(config)
state.language_switcher(paths, config)

# Routing: default to the wizard when there is no project or setup is unfinished,
# otherwise default to the dashboard. The first page in the list is the default.
_wizard_page = st.Page(_page_wizard, title=t("ui.sidebar.nav_wizard"))
_dashboard_page = st.Page(_page_dashboard, title=t("ui.sidebar.nav_dashboard"))
_pilot_page = st.Page(_page_pilot, title=t("ui.pages.pilot"))
_review_page = st.Page(_page_review, title=t("ui.pages.review"))
_results_page = st.Page(_page_results, title=t("ui.pages.results"))
_advanced_page = st.Page(_page_advanced, title=t("ui.sidebar.nav_advanced"))
_settings_page = st.Page(_page_settings, title=t("ui.sidebar.nav_settings"))

_wizard_default = paths is None or not state.ui_state_load(paths).get("wizard_done")
if _wizard_default:
    _pages = [_wizard_page, _dashboard_page, _settings_page]
    _nav_pages = {
        "wizard": _wizard_page,
        "dashboard": _dashboard_page,
        "settings": _settings_page,
    }
else:
    # The wizard stays reachable after setup (M2 §5.1: only the ordering flips).
    _pages = [
        _dashboard_page,
        _pilot_page,
        _review_page,
        _results_page,
        _advanced_page,
        _wizard_page,
        _settings_page,
    ]
    _nav_pages = {
        "dashboard": _dashboard_page,
        "pilot": _pilot_page,
        "review": _review_page,
        "results": _results_page,
        "advanced": _advanced_page,
        "wizard": _wizard_page,
        "settings": _settings_page,
    }

# Publish the concrete page objects of the *active* navigation so page bodies
# (e.g. the dashboard's review card) can render real page links without
# importing this entry script. Keyed only for currently-registered pages, so a
# link target is never a page missing from the navigation.
st.session_state["nav_pages"] = _nav_pages

st.navigation(_pages).run()
