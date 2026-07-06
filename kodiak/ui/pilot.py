"""Pilot page: code a small random sample with every model, then inspect the
disagreements before committing to the full run (plan §8.5, M3_CONTRACT §7.5).

The pilot round runs in a background thread following the dashboard pattern
exactly (:func:`kodiak.ui.dashboard._start_code_thread`): the worker only ever
mutates plain Python data (a ``{model: CodingProgress}`` progress dict and a
result holder) — it never touches Streamlit, whose script context is bound to
the main thread. The main script polls ``thread.is_alive()`` and redraws one
progress bar per model (reusing ``dashboard._render_progress``) until the run
finishes, then stows the :class:`~kodiak.workflow.PilotResult` in session state
and renders it below.

Rendering the results reveals LLM labels, so it flags the session via
:func:`kodiak.ui.state.mark_labels_seen` — the blind-coding page turns that flag
into a blindness warning.
"""

from __future__ import annotations

import os
import threading
import time

import pandas as pd
import streamlit as st

from kodiak import coding, workflow
from kodiak.config import ProjectPaths
from kodiak.i18n import t
from kodiak.ui import dashboard, state

# Session keys: the running thread bag and the finished result to keep rendering.
_RUN_KEY = "pilot_run"
_RESULT_KEY = "pilot_result"


# --------------------------------------------------------------------------- #
# Page entry
# --------------------------------------------------------------------------- #
def render(paths: ProjectPaths) -> None:
    """Render the pilot page for the open project."""
    st.title(t("ui.pages.pilot"))

    config, config_err = state.load_config_safe(paths)
    if config is None:
        st.error(config_err or "")
        return
    codebuch, codebuch_err = state.load_codebuch_safe(paths)
    if codebuch is None:
        st.error(codebuch_err or "")
        return
    codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")

    st.info(t("ui.pilot.intro"))
    n = st.number_input(
        t("ui.pilot.n_label"), min_value=1, value=30, step=1, key="pilot_n"
    )
    order_test = st.checkbox(
        t("ui.pilot.order_label"), help=t("ui.pilot.order_help"), key="pilot_order"
    )

    _run_controls(
        paths,
        config,
        codebuch,
        codebuch_raw,
        n=int(n),
        reihenfolge_test=order_test,
    )

    result = st.session_state.get(_RESULT_KEY)
    if result is not None:
        _render_result(result)


# --------------------------------------------------------------------------- #
# Background run (start → poll → store), mirroring the dashboard coding card
# --------------------------------------------------------------------------- #
def _run_controls(
    paths: ProjectPaths,
    config,
    codebuch,
    codebuch_raw: str,
    *,
    n: int,
    reihenfolge_test: bool,
) -> None:
    """Start / poll / stow the background pilot run within one script run.

    A run started here (or found still alive from a previous script run) is
    polled to completion: while the thread lives we redraw a progress bar per
    model; afterwards we clear the session entry and stow the result (or surface
    the exception). While a run is active the start button is hidden.
    """
    run_state = st.session_state.get(_RUN_KEY)
    # Ignore a run bag owned by a different project (switched mid-run): show the
    # start button here but leave the foreign bag intact for its own page.
    if run_state is not None and run_state.get("project") != str(paths.db):
        run_state = None

    if run_state is None:
        if not st.button(t("ui.pilot.start"), key="pilot_start"):
            return
        run_state = _start_pilot_thread(
            paths,
            config,
            codebuch,
            codebuch_raw=codebuch_raw,
            n=n,
            reihenfolge_test=reihenfolge_test,
        )
        st.session_state[_RUN_KEY] = run_state

    # Poll to completion inside this script run.
    st.info(t("ui.pilot.laeuft"))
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
        # Rerun once so the finished result renders on a clean pass — otherwise
        # the "Pilot running…" banner drawn above the poll loop lingers together
        # with the results on the completing run (there is no rerun after it).
        st.rerun()


def _start_pilot_thread(
    paths: ProjectPaths,
    config,
    codebuch,
    *,
    codebuch_raw: str,
    n: int,
    reihenfolge_test: bool,
) -> dict:
    """Spawn the pilot worker; return the shared {thread, progress, result} bag.

    The worker never touches Streamlit: the progress callback only writes into a
    plain dict, and the result (or exception) is captured in a holder dict.
    """
    db = state.get_db(paths)
    progress_dict: dict[str, coding.CodingProgress] = {}
    result_holder: dict[str, object] = {}

    def on_progress(snapshot: coding.CodingProgress) -> None:
        progress_dict[snapshot.modell] = snapshot

    def worker() -> None:
        try:
            result_holder["result"] = workflow.run_pilot(
                db,
                config,
                codebuch,
                codebuch_raw=codebuch_raw,
                env=os.environ,
                ergebnisse=paths.ergebnisse,
                n=n,
                reihenfolge_test=reihenfolge_test,
                progress=on_progress,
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
# Result rendering
# --------------------------------------------------------------------------- #
def _render_result(result) -> None:
    """Render a finished :class:`~kodiak.workflow.PilotResult` (diagnostic only)."""
    # A paused pilot (a model errored out) surfaces the same per-model pause
    # hint the dashboard uses and shows no diagnostic output (no labels leak).
    if result.paused:
        for name, stats in result.stats.items():
            message = stats.get("fehler")
            if message:
                st.error(
                    t(
                        "ui.dashboard.card_code.paused_hint",
                        model=name,
                        message=message,
                    )
                )
        return

    # Everything below reveals model labels → arm the blindness warning.
    state.mark_labels_seen()

    # 1) Per-model coding stats.
    for modell, stats in result.stats.items():
        st.markdown(
            t(
                "ui.pilot.stats",
                modell=modell,
                ok=stats.get("n_ok", 0),
                invalid=stats.get("n_invalid", 0),
            )
        )

    # 2) Consistency between models (diagnostic alpha table).
    st.subheader(t("ui.pilot.konsistenz"))
    st.caption(t("report.block.hinweis_konsistenz"))
    st.dataframe(_alpha_frame(result.report), hide_index=True)

    # 3) Confusion between two models (pairwise; consistency, never validity).
    st.subheader(t("ui.pilot.konfusion"))
    if result.confusion:
        labels = [
            f"{c.ref_label} → {c.pred_coder_name} · {c.variable}"
            for c in result.confusion
        ]
        idx = st.selectbox(
            t("ui.pilot.paar_label"),
            range(len(result.confusion)),
            format_func=lambda i: labels[i],
            key="pilot_confusion_pair",
        )
        chosen = result.confusion[idx]
        st.dataframe(
            pd.DataFrame(
                chosen.matrix, index=chosen.categories, columns=chosen.categories
            )
        )

    # 4) Dissent cases (models disagree on >= 1 variable).
    st.subheader(t("ui.pilot.dissens_titel"))
    if not result.dissens:
        st.info(t("ui.pilot.kein_dissens"))
    else:
        for fall in result.dissens:
            label = fall.text[:120]
            with st.expander(label):
                st.write(fall.text)
                st.markdown(_dissens_table(fall))

    # 5) Category-order test (only if it ran; else the skip info; else nothing).
    if result.order_test is not None:
        st.subheader(t("ui.pilot.order_titel"))
        st.dataframe(_order_frame(result.order_test), hide_index=True)
    elif result.order_test_uebersprungen:
        st.subheader(t("ui.pilot.order_titel"))
        st.info(result.order_test_uebersprungen)

    # 6) What to do next.
    st.info(t("ui.pilot.naechste_schritte"))


def _fmt(value: float | None) -> str:
    """Three-decimal float, or an en dash for ``None`` (undefined)."""
    return f"{value:.3f}" if value is not None else "–"


def _fmt_ci(low: float | None, high: float | None) -> str:
    """Combined ``low–high`` confidence interval, or an en dash when undefined."""
    if low is None or high is None:
        return "–"
    return f"{low:.3f}–{high:.3f}"


def _alpha_frame(report) -> pd.DataFrame:
    """Per-variable diagnostic alpha table (3 decimals, None → '–')."""
    rows = []
    for r in report.per_variable.values():
        rows.append(
            {
                t("report.spalte.variable"): r.variable,
                t("report.spalte.alpha"): _fmt(r.alpha),
                t("report.spalte.ci"): _fmt_ci(r.ci_low, r.ci_high),
                t("report.spalte.prozent"): _fmt(r.percent_agreement),
                t("report.spalte.n_units"): r.n_units,
                t("report.spalte.n_coders"): r.n_coders,
            }
        )
    return pd.DataFrame(rows)


def _md_cell(text: str) -> str:
    """Make ``text`` safe for a single Markdown table cell (no pipes/newlines)."""
    return text.replace("\n", " ").replace("|", "\\|")


def _dissens_table(fall) -> str:
    """Render a variable × coder Markdown table of ``value — begruendung``.

    Variables with an actual dissent (``variablen_mit_dissens``) are bolded.
    A Markdown table lets us bold the row label — a ``st.dataframe`` cannot.
    """
    coders = sorted({name for cod in fall.codings.values() for name in cod})
    header = "| " + " | ".join([t("report.spalte.variable"), *coders]) + " |"
    sep = "| " + " | ".join(["---"] * (len(coders) + 1)) + " |"
    lines = [header, sep]
    for var, per_coder in fall.codings.items():
        cells = []
        for name in coders:
            pair = per_coder.get(name)
            if pair is None:
                cells.append("")
                continue
            value, begruendung = pair
            value_txt = value if value is not None else "–"
            cell = f"{value_txt} — {begruendung}" if begruendung else value_txt
            cells.append(_md_cell(cell))
        label = f"**{var}**" if var in fall.variablen_mit_dissens else var
        lines.append("| " + " | ".join([label, *cells]) + " |")
    return "\n".join(lines)


def _order_frame(order_test) -> pd.DataFrame:
    """Order-test table: per-category shares (original vs permuted) + max shift.

    The shift is shown in percentage points (``max_verschiebung`` is 0..1),
    one decimal.
    """
    rows = []
    for vv in order_test:
        original = ", ".join(
            f"{cat}: {share:.2f}"
            for cat, share in zip(vv.kategorien, vv.anteil_original)
        )
        permuted = ", ".join(
            f"{cat}: {share:.2f}"
            for cat, share in zip(vv.kategorien, vv.anteil_permutiert)
        )
        rows.append(
            {
                t("report.spalte.variable"): vv.variable,
                t("report.spalte.coder"): vv.coder_name,
                t("ui.pilot.order_spalte_original"): original,
                t("ui.pilot.order_spalte_permutiert"): permuted,
                t("ui.pilot.order_spalte_shift"): f"{vv.max_verschiebung * 100:.1f}",
            }
        )
    return pd.DataFrame(rows)
