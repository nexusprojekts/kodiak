"""Onboarding wizard: a resumable, seven-step setup flow (M2_CONTRACT §5.4).

``render_landing`` is shown when no project is selected — an intro plus the
create-project form (wizard step 1). ``render`` drives the step machine for an
open project: it reads/writes the step from ``<project>/.ui_state.json`` via
``state``, renders the matching section form from :mod:`kodiak.ui.forms`, and
advances on save. Step 7 additionally shows a summary and cost estimate and a
finish button that marks the wizard done.

All user-facing text goes through ``kodiak.i18n.t`` with the §6 catalog keys.
"""

from __future__ import annotations

import re

import streamlit as st

from kodiak import coding
from kodiak.config import (
    Config,
    KonfigurationsFehler,
    ProjectPaths,
    ProjektConfig,
    init_project,
    save_config,
)
from kodiak.i18n import get_language, t
from kodiak.ui import forms, state

_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_TOTAL_STEPS = 7
_STEP_TITLE_KEYS = {
    1: "ui.wizard.step1.title",
    2: "ui.wizard.step2.title",
    3: "ui.wizard.step3.title",
    4: "ui.wizard.step4.title",
    5: "ui.wizard.step5.title",
    6: "ui.wizard.step6.title",
    7: "ui.wizard.step7.title",
}


# --------------------------------------------------------------------------- #
# Landing (no project) = wizard step 1
# --------------------------------------------------------------------------- #
def render_landing() -> None:
    st.title(t("ui.landing.title"))
    st.write(t("ui.landing.intro"))

    name = st.text_input(
        t("ui.wizard.step1.name"), help=t("ui.wizard.step1.name_help"), key="landing_name"
    )
    beschreibung = st.text_input(
        t("ui.wizard.step1.beschreibung"), key="landing_beschreibung"
    )
    if st.button(t("ui.wizard.step1.create"), key="landing_create"):
        if not _NAME_RE.match(name or ""):
            st.error(t("ui.wizard.step1.err_invalid_name"))
            return
        try:
            paths = init_project(name)
        except KonfigurationsFehler as exc:
            st.error(str(exc))
            return
        config = Config(
            projekt=ProjektConfig(name=name, beschreibung=beschreibung or None),
            sprache=get_language(),
        )
        save_config(config, paths.config_yaml)
        state.set_project(name)
        state.ui_state_save(paths, wizard_step=2)
        st.success(t("ui.wizard.step1.created", path=paths.root))
        st.rerun()


# --------------------------------------------------------------------------- #
# Wizard step machine (project open)
# --------------------------------------------------------------------------- #
def render(paths: ProjectPaths | None) -> None:
    if paths is None:
        render_landing()
        return

    config, err = state.load_config_safe(paths)
    if err is not None or config is None:
        st.error(t("ui.error.config_invalid", message=err or ""))
        return

    ui_state = state.ui_state_load(paths)
    step = max(1, min(_TOTAL_STEPS, int(ui_state.get("wizard_step", 1))))

    st.title(t("ui.wizard.title"))
    st.header(
        t("ui.wizard.progress", n=step, total=_TOTAL_STEPS, title=t(_STEP_TITLE_KEYS[step]))
    )
    st.progress(step / _TOTAL_STEPS)
    st.caption(t("ui.wizard.resumable"))

    if step > 1 and st.button(t("ui.common.back"), key="wiz_back"):
        state.ui_state_save(paths, wizard_step=step - 1)
        st.rerun()

    save_label = t("ui.wizard.save_next")
    if step == 1:
        result = forms.projekt_form(config, submit_label=save_label, key_prefix="wiz_")
        _advance(paths, result, 2)
    elif step == 2:
        result = forms.datenquelle_form(
            config, paths=paths, submit_label=save_label, key_prefix="wiz_"
        )
        _advance(paths, result, 3)
    elif step == 3:
        db = state.get_db(paths)
        result = forms.segmentierung_form(
            config, paths=paths, db=db, submit_label=save_label, key_prefix="wiz_"
        )
        _advance(paths, result, 4)
    elif step == 4:
        _render_codebook_step(paths, save_label)
    elif step == 5:
        result = forms.modelle_form(
            config, paths=paths, submit_label=save_label, key_prefix="wiz_"
        )
        _advance(paths, result, 6)
    elif step == 6:
        result = forms.pruefung_form(config, submit_label=save_label, key_prefix="wiz_")
        _advance(paths, result, 7)
    elif step == 7:
        _render_step7(config, paths, save_label)


def _advance(paths: ProjectPaths, result: Config | None, next_step: int) -> None:
    """Persist a returned config and advance the wizard to ``next_step``."""
    if result is None:
        return
    save_config(result, paths.config_yaml)
    state.ui_state_save(paths, wizard_step=next_step)
    st.rerun()


def _render_codebook_step(paths: ProjectPaths, save_label: str) -> None:
    cb_raw = (
        paths.codebuch_yaml.read_text(encoding="utf-8")
        if paths.codebuch_yaml.exists()
        else None
    )
    result = forms.codebuch_form(
        cb_raw, paths=paths, submit_label=save_label, key_prefix="wiz_"
    )
    if result is None:
        return
    # Hash discipline (§2.3): write verbatim only when the text actually changed,
    # so an unchanged codebook does not spawn a new prompt version.
    current = (
        paths.codebuch_yaml.read_text(encoding="utf-8")
        if paths.codebuch_yaml.exists()
        else None
    )
    if result != current:
        paths.codebuch_yaml.write_text(result, encoding="utf-8")
    state.ui_state_save(paths, wizard_step=5)
    st.rerun()


def _render_step7(config: Config, paths: ProjectPaths, save_label: str) -> None:
    result = forms.auswertung_form(
        config, paths=paths, submit_label=save_label, key_prefix="wiz_"
    )
    if result is not None:
        save_config(result, paths.config_yaml)
        state.ui_state_save(paths, wizard_step=7)
        st.rerun()

    _render_summary(config, paths)

    if st.button(t("ui.wizard.step7.finish"), key="wiz_finish"):
        state.ui_state_save(paths, wizard_done=True)
        st.success(t("ui.wizard.step7.finished"))


def _render_summary(config: Config, paths: ProjectPaths) -> None:
    st.subheader(t("ui.wizard.step7.summary"))

    importer = config.import_.importer if config.import_ else t("ui.common.none_option")
    st.write(f"{t('ui.wizard.step2.importer')}: {importer}")
    st.write(f"{t('ui.wizard.step3.strategie')}: {config.segmentierung.strategie}")

    codebuch, _ = state.load_codebuch_safe(paths)
    n_vars = len(codebuch.variablen) if codebuch is not None else 0
    st.write(f"{t('ui.wizard.step4.variables')}: {n_vars}")

    st.write(f"{t('ui.wizard.step5.configured')}:")
    if config.modelle:
        for m in config.modelle:
            suffix = f" ({t('ui.common.active')})" if m.aktiv else ""
            st.write(f"- {m.name}{suffix}")
    else:
        st.write(f"- {t('ui.common.none_option')}")

    st.write(
        f"{t('ui.wizard.step6.stichprobe')}: {config.pruefung.stichprobe_prozent}"
    )
    st.write(f"{t('ui.wizard.step7.zeiteinheit')}: {config.auswertung.zeiteinheit}")

    _render_cost_estimate(config, paths, codebuch)


def _render_cost_estimate(config: Config, paths: ProjectPaths, codebuch) -> None:
    st.subheader(t("ui.wizard.step7.cost_header"))
    db = state.get_db(paths)
    n_segments = db.count_segments()
    if n_segments > 0 and codebuch is not None:
        costs = coding.estimate_cost(config, codebuch, n_segments)
        for name, eur in costs.items():
            st.write(t("ui.wizard.step7.cost_row", model=name, eur=f"{eur:.2f}"))
        st.caption(t("ui.wizard.step7.cost_note"))
    else:
        st.info(t("ui.wizard.step7.cost_unavailable"))
