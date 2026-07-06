"""Advanced page: the prompt-stability diagnostic module (plan §8.9, M5_CONTRACT §5).

This page hosts the prompt-stability module: it paraphrases the system-prompt
scaffold ``n`` times, codes a random subsample once with every variant (original
+ paraphrases) by every active model, and computes Krippendorff's alpha *across
the variants* per model × variable (inter-prompt reliability, Barrie,
Palaiologou & Törnberg 2024). The module is **diagnostic only** — never a
validity claim and never a claim about the reliability of the coded data; the
i18n texts carry that framing verbatim.

The paraphrases live in a user-editable YAML file
(:data:`kodiak.stability.PARAPHRASE_FILENAME`) next to ``config.yaml``. When it
is missing the page offers a *generate* button; when present it shows one text
area per paraphrase with *save* / *regenerate* buttons. The stability run itself
uses the same background-thread + polled-progress pattern as the dashboard
coding card (:func:`kodiak.ui.dashboard._start_code_thread` /
:func:`~kodiak.ui.dashboard._render_progress`): the worker only ever mutates
plain Python data, and the main script polls ``thread.is_alive()`` until it
finishes, then reruns once so the finished result renders on a clean pass (no
stale "run in progress" banner).
"""

from __future__ import annotations

import os
import threading
import time

import pandas as pd
import streamlit as st

from kodiak import stability
from kodiak.config import KodiakError, ProjectPaths
from kodiak.i18n import t
from kodiak.stability import PARAPHRASE_FILENAME
from kodiak.ui import dashboard, state

# Session keys: the running thread bag and the finished result to keep rendering.
_RUN_KEY = "adv_stab_run"
_RESULT_KEY = "adv_stab_result"
# Prefix of the per-paraphrase text-area widget keys (adv_stab_para_<i>).
_PARA_KEY_PREFIX = "adv_stab_para_"
# Provenance written into the paraphrase file when saved/edited through the UI.
_UI_GENERATOR = "manual (UI)"


# --------------------------------------------------------------------------- #
# Page entry
# --------------------------------------------------------------------------- #
def render(paths: ProjectPaths) -> None:
    """Render the advanced (prompt-stability) page for the open project."""
    st.title(t("ui.advanced.title"))
    st.subheader(t("ui.advanced.stab_titel"))
    st.info(t("ui.advanced.stab_intro"))

    config, config_err = state.load_config_safe(paths)
    if config is None:
        st.error(config_err or "")
        return
    codebuch, codebuch_err = state.load_codebuch_safe(paths)
    if codebuch is None:
        st.error(codebuch_err or "")
        return
    codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")

    # --- controls ---------------------------------------------------------- #
    n = st.number_input(
        t("ui.advanced.stab_n_label"),
        min_value=1,
        value=int(config.stabilitaet.subsample_n),
        step=1,
        key="adv_stab_n",
    )
    mock = bool(st.checkbox(t("ui.advanced.stab_mock"), key="adv_stab_mock"))

    _paraphrase_management(paths, config, codebuch, force_mock=mock)
    _run_controls(
        paths, config, codebuch, codebuch_raw, n=int(n), force_mock=mock
    )

    result = st.session_state.get(_RESULT_KEY)
    if result is not None:
        _render_result(result)


# --------------------------------------------------------------------------- #
# Paraphrase management (generate / edit / save / regenerate)
# --------------------------------------------------------------------------- #
def _paraphrase_management(paths: ProjectPaths, config, codebuch, *, force_mock: bool) -> None:
    """Generate the paraphrase file, or edit/save/regenerate an existing one."""
    para_path = paths.root / PARAPHRASE_FILENAME

    if not para_path.exists():
        st.caption(t("ui.advanced.stab_no_paraphrases"))
        if st.button(t("ui.advanced.stab_generate"), key="adv_stab_generate"):
            if _generate_and_save(para_path, config, codebuch, force_mock=force_mock):
                # Re-render so the freshly written file is picked up as text areas
                # (avoids showing the finished result together with the banner).
                st.rerun()
        return

    st.caption(t("ui.advanced.stab_edit_hint"))
    try:
        paraphrasen = stability.load_paraphrases(para_path)
    except KodiakError as exc:
        st.error(str(exc))
        return

    edited: list[str] = []
    for i, para in enumerate(paraphrasen):
        edited.append(
            st.text_area(
                t("ui.advanced.stab_paraphrase_label", i=i + 1),
                value=para,
                key=f"{_PARA_KEY_PREFIX}{i}",
            )
        )

    if st.button(t("ui.advanced.stab_save"), key="adv_stab_save"):
        try:
            # Validation runs as part of saving: each text must keep exactly the
            # three placeholders (surfaces error.stability.paraphrase_ungueltig).
            for idx, text in enumerate(edited, start=1):
                stability._validate_paraphrase(text, idx)
            stability.save_paraphrases(para_path, edited, erzeugt_von=_UI_GENERATOR)
        except KodiakError as exc:
            st.error(str(exc))
        else:
            st.success(t("ui.advanced.stab_saved", pfad=para_path))

    if st.button(t("ui.advanced.stab_regenerate"), key="adv_stab_regen"):
        if _generate_and_save(para_path, config, codebuch, force_mock=force_mock):
            _clear_paraphrase_widgets()
            st.rerun()


def _generate_and_save(para_path, config, codebuch, *, force_mock: bool) -> bool:
    """Generate + persist the paraphrase file; return True on success."""
    try:
        paraphrasen, erzeugt_von = stability.generate_paraphrases(
            config, codebuch, env=os.environ, force_mock=force_mock
        )
        stability.save_paraphrases(para_path, paraphrasen, erzeugt_von=erzeugt_von)
    except KodiakError as exc:
        st.error(str(exc))
        return False
    return True


def _clear_paraphrase_widgets() -> None:
    """Drop the per-paraphrase text-area session values so a regenerate reloads them."""
    for key in [k for k in st.session_state if k.startswith(_PARA_KEY_PREFIX)]:
        del st.session_state[key]


# --------------------------------------------------------------------------- #
# Background run (start → poll → store), mirroring the dashboard coding card
# --------------------------------------------------------------------------- #
def _run_controls(
    paths: ProjectPaths, config, codebuch, codebuch_raw: str, *, n: int, force_mock: bool
) -> None:
    """Start / poll / stow the background stability run within one script run.

    A run started here (or found still alive from a previous script run) is
    polled to completion; while the thread lives we redraw a progress bar per
    model. Once it finishes we clear the session entry, stow the result (or
    surface the exception) and rerun once — so the finished result renders on a
    fresh pass without the stale "run in progress" banner.
    """
    run_state = st.session_state.get(_RUN_KEY)
    # Ignore a run bag owned by a different project (switched mid-run): show the
    # start button here but leave the foreign bag intact for its own page.
    if run_state is not None and run_state.get("project") != str(paths.db):
        run_state = None

    if run_state is None:
        if not st.button(t("ui.advanced.stab_start"), key="adv_stab_start"):
            return
        run_state = _start_stability_thread(
            paths, config, codebuch, codebuch_raw=codebuch_raw, n=n, force_mock=force_mock
        )
        st.session_state[_RUN_KEY] = run_state

    # Poll to completion inside this script run.
    st.info(t("ui.advanced.stab_running"))
    thread = run_state["thread"]
    progress_dict = run_state["progress_dict"]
    bars: dict[str, st.delta_generator.DeltaGenerator] = {}
    while thread.is_alive():
        dashboard._render_progress(progress_dict, bars)
        time.sleep(0.5)
    thread.join()
    dashboard._render_progress(progress_dict, bars)

    st.session_state.pop(_RUN_KEY, None)
    holder = run_state["result_holder"]
    exc = holder.get("exception")
    if exc is not None:
        st.session_state.pop(_RESULT_KEY, None)
        st.error(str(exc))
        return
    result = holder.get("result")
    if result is not None:
        st.session_state[_RESULT_KEY] = result
        st.rerun()


def _start_stability_thread(
    paths: ProjectPaths, config, codebuch, *, codebuch_raw: str, n: int, force_mock: bool
) -> dict:
    """Spawn the stability worker; return the shared {thread, progress, result} bag.

    The worker never touches Streamlit: the progress callback only writes into a
    plain dict, and the result (or exception) is captured in a holder dict.
    """
    db = state.get_db(paths)
    progress_dict: dict[str, object] = {}
    result_holder: dict[str, object] = {}

    def on_progress(snapshot) -> None:  # snapshot: coding.CodingProgress
        progress_dict[snapshot.modell] = snapshot

    def worker() -> None:
        try:
            result_holder["result"] = stability.run_stability(
                db,
                config,
                codebuch,
                codebuch_raw=codebuch_raw,
                env=os.environ,
                project_dir=paths.root,
                ergebnisse=paths.ergebnisse,
                n=n,
                force_mock=force_mock,
                progress=on_progress,
                log_dir=paths.log,
            )
        except Exception as exc:  # surfaced to the UI on the main thread
            result_holder["exception"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return {
        "thread": thread,
        "progress_dict": progress_dict,
        "result_holder": result_holder,
        "project": str(paths.db),
    }


# --------------------------------------------------------------------------- #
# Result rendering (diagnostic only)
# --------------------------------------------------------------------------- #
def _render_result(result) -> None:
    """Render a finished :class:`~kodiak.stability.StabilityRunResult`."""
    st.success(t("ui.advanced.stab_done"))
    st.subheader(t("ui.advanced.stab_result_titel"))
    st.dataframe(_alpha_frame(result), hide_index=True)


def _alpha_frame(result) -> pd.DataFrame:
    """One row per model × variable (alpha 3 decimals, None → '–')."""
    rows = []
    for model, per_variable in result.alphas.items():
        for variable, info in per_variable.items():
            alpha = info.get("alpha")
            rows.append(
                {
                    t("report.stab.spalte_modell"): model,
                    t("report.stab.spalte_variable"): variable,
                    t("report.stab.spalte_alpha"): (
                        f"{alpha:.3f}" if alpha is not None else "–"
                    ),
                    t("report.stab.spalte_n"): info.get("n_units"),
                    t("report.stab.spalte_varianten"): info.get("n_varianten"),
                }
            )
    return pd.DataFrame(rows)
