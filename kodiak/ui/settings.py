"""Settings page: edit the project configuration through the wizard forms.

The settings page reuses the reusable section forms from :mod:`kodiak.ui.forms`
(one per wizard step) inside tabs, each with a plain "Save" submit label and a
``settings_`` key prefix so its widget keys never collide with the wizard's.
Saving a form writes ``config.yaml`` (or, for the codebook tab, the returned
YAML text — only when it differs from the file, preserving the prompt-version
hash). The language switcher lives in the sidebar, not here (M2_CONTRACT §5.6).
"""

from __future__ import annotations

import streamlit as st

from kodiak.config import ProjectPaths, save_config
from kodiak.i18n import t
from kodiak.ui import forms, state


def render(paths: ProjectPaths) -> None:
    """Render the settings page for the open project."""
    st.title(t("ui.settings.title"))
    st.caption(t("ui.settings.note"))

    config, config_err = state.load_config_safe(paths)
    if config is None:
        st.error(t("ui.error.config_invalid", message=config_err or ""))
        return

    db = state.get_db(paths)
    save_label = t("ui.common.save")
    titles = [t(f"ui.wizard.step{n}.title") for n in range(1, 8)]
    tabs = st.tabs(titles)

    with tabs[0]:  # step 1 — Projekt
        updated = forms.projekt_form(
            config, submit_label=save_label, key_prefix="settings_"
        )
        _save_config(updated, paths)

    with tabs[1]:  # step 2 — Datenquelle
        updated = forms.datenquelle_form(
            config, paths=paths, submit_label=save_label, key_prefix="settings_"
        )
        _save_config(updated, paths)

    with tabs[2]:  # step 3 — Segmentierung & Filter
        updated = forms.segmentierung_form(
            config,
            paths=paths,
            db=db,
            submit_label=save_label,
            key_prefix="settings_",
        )
        _save_config(updated, paths)

    with tabs[3]:  # step 4 — Codebuch
        _codebook_tab(paths, save_label)

    with tabs[4]:  # step 5 — Modelle
        updated = forms.modelle_form(
            config, paths=paths, submit_label=save_label, key_prefix="settings_"
        )
        _save_config(updated, paths)

    with tabs[5]:  # step 6 — Reliabilität & Prüfung
        updated = forms.pruefung_form(
            config, submit_label=save_label, key_prefix="settings_"
        )
        _save_config(updated, paths)

    with tabs[6]:  # step 7 — Auswertung & Abschluss
        updated = forms.auswertung_form(
            config, paths=paths, submit_label=save_label, key_prefix="settings_"
        )
        _save_config(updated, paths)


def _save_config(updated, paths: ProjectPaths) -> None:
    """Persist an updated config (form returned non-None) and confirm."""
    if updated is None:
        return
    save_config(updated, paths.config_yaml)
    st.success(t("ui.common.saved"))


def _codebook_tab(paths: ProjectPaths, save_label: str) -> None:
    """Codebook editor tab: write the returned YAML only when it changed.

    Writing verbatim (and skipping a no-op write) keeps the prompt-version hash
    stable — a save only creates a new prompt version when the text really
    differs (M2_CONTRACT §2.3 codebook hash discipline).
    """
    current = None
    if paths.codebuch_yaml.exists():
        current = paths.codebuch_yaml.read_text(encoding="utf-8")

    new_yaml = forms.codebuch_form(
        current, paths=paths, submit_label=save_label, key_prefix="settings_"
    )
    if new_yaml is None:
        return
    if new_yaml != (current or ""):
        paths.codebuch_yaml.write_text(new_yaml, encoding="utf-8")
    st.success(t("ui.common.saved"))
