"""Dashboard page: five workflow cards (import → segment → code → review → analyze).

Each card is a bordered container that shows the current state and offers the
single action that advances the pipeline. The cards drive the same
:mod:`kodiak.workflow` orchestration the CLI uses, so behavior is identical
across the two front-ends (M2_CONTRACT §5.5).

The coding card runs in a background thread with a polled progress dict: the
worker only ever mutates plain Python data (a ``{model: CodingProgress}`` dict
and a result holder) — it never touches Streamlit, because Streamlit's script
context is bound to the main thread. The main thread polls ``thread.is_alive()``
and redraws one progress bar per model until the run finishes. Interruption is
safe by design: stored codings are kept and a resume fills the gaps (the DB's
UNIQUE constraint is the resume mechanism).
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
from kodiak.ui import state


# --------------------------------------------------------------------------- #
# Page entry
# --------------------------------------------------------------------------- #
def render(paths: ProjectPaths) -> None:
    """Render the dashboard for the open project."""
    st.title(t("ui.dashboard.title"))

    config, config_err = state.load_config_safe(paths)
    if config is None:
        # A broken config.yaml blocks every card — nothing can run without it.
        st.error(t("ui.error.config_invalid", message=config_err or ""))
        return

    # A broken codebook only blocks the cards that need it (coding + analysis);
    # import/segmentation/review still work, so we keep the error local to them.
    codebuch, codebuch_err = state.load_codebuch_safe(paths)
    db = state.get_db(paths)

    _card_import(paths, db, config)
    _card_segment(db, config)
    # M4: the relevance-filter card sits between segmentation and coding, and
    # only exists when the filter is active (minimal path keeps five cards).
    if config.relevanzfilter and config.relevanzfilter.aktiv:
        _card_filter(paths, db, config, codebuch, codebuch_err)
    _card_code(paths, db, config, codebuch, codebuch_err)
    _card_review(paths, db)
    _card_analyze(paths, db, config, codebuch, codebuch_err)


# --------------------------------------------------------------------------- #
# Card 1 — Import
# --------------------------------------------------------------------------- #
def _card_import(paths: ProjectPaths, db, config) -> None:
    with st.container(border=True):
        st.subheader(t("ui.dashboard.card_import.title"))
        n_docs = db.count_documents()
        st.metric(
            label=t("ui.dashboard.card_import.docs", n=n_docs), value=n_docs
        )
        if config.import_ is None:
            st.caption(t("ui.dashboard.card_import.not_configured"))
        else:
            st.caption(
                t("ui.dashboard.card_import.importer", name=config.import_.importer)
            )

        label = (
            t("ui.dashboard.card_import.rerun")
            if n_docs > 0
            else t("ui.dashboard.card_import.run")
        )
        if st.button(
            label, key="dash_import_run", disabled=config.import_ is None
        ):
            with st.spinner():
                result = workflow.run_import(db, config, project_dir=paths.root)
            st.success(
                t(
                    "ui.dashboard.card_import.result",
                    n_new=result.n_new,
                    n_skip=result.n_skipped,
                )
            )


# --------------------------------------------------------------------------- #
# Card 2 — Segmentation
# --------------------------------------------------------------------------- #
def _card_segment(db, config) -> None:
    with st.container(border=True):
        st.subheader(t("ui.dashboard.card_segment.title"))
        n_seg = db.count_segments()
        st.metric(
            label=t("ui.dashboard.card_segment.segments", n=n_seg), value=n_seg
        )
        st.caption(
            t(
                "ui.dashboard.card_segment.strategie",
                name=config.segmentierung.strategie,
            )
        )

        if st.button(t("ui.dashboard.card_segment.run"), key="dash_segment_run"):
            with st.spinner():
                result = workflow.run_segment(db, config)
            for source_id, position in result.long_segments:
                st.warning(
                    t(
                        "ui.dashboard.card_segment.warn_long",
                        doc=source_id,
                        positions=position,
                    )
                )
            st.success(
                t(
                    "ui.dashboard.card_segment.result",
                    n=result.n_segments,
                    m=result.n_documents,
                )
            )


# --------------------------------------------------------------------------- #
# Card 2b — Relevance filter (M4; only when config.relevanzfilter.aktiv)
# --------------------------------------------------------------------------- #
def _card_filter(paths: ProjectPaths, db, config, codebuch, codebuch_err) -> None:
    with st.container(border=True):
        st.subheader(t("ui.dashboard.card_filter.title"))
        st.caption(t("ui.dashboard.card_filter.desc"))

        # The filter's LLM stage needs the codebook context; a broken codebook
        # blocks it just like the coding card.
        if codebuch is None:
            st.error(t("ui.error.codebuch_invalid", message=codebuch_err or ""))
            return

        counts = db.count_segments_by_relevance()
        st.caption(
            t(
                "ui.dashboard.card_filter.status",
                relevant=counts["relevant"],
                irrelevant=counts["irrelevant"],
                offen=counts["offen"],
            )
        )
        _filter_run_controls(paths, db, config, codebuch)


def _filter_run_controls(paths: ProjectPaths, db, config, codebuch) -> None:
    """Start / poll / render the background relevance-filter run (code-card style).

    Mirrors :func:`_code_run_controls`: a run started here (or found alive from a
    previous script run) is polled to completion; while it lives a single
    progress bar is redrawn, then the outcome is shown. Interruption is safe —
    each verdict is persisted immediately, a rerun resumes.
    """
    run_state = st.session_state.get("filter_run")
    # Ignore a run bag owned by a different project (switched mid-run): fall
    # through to the start button here, but leave the foreign bag intact so its
    # own dashboard resumes polling when the user switches back.
    if run_state is not None and run_state.get("project") != str(paths.db):
        run_state = None

    if run_state is None:
        alle = st.checkbox(
            t("ui.dashboard.card_filter.alle"), key="dash_filter_alle"
        )
        # Reuse the coding card's mock LABEL key (no dedicated filter label);
        # the widget key stays distinct so both checkboxes can coexist.
        mock = st.checkbox(
            t("ui.dashboard.card_code.mock_toggle"), key="dash_filter_mock"
        )
        if not st.button(t("ui.dashboard.card_filter.start"), key="dash_filter_start"):
            return
        run_state = _start_filter_thread(
            paths, db, config, codebuch, force_mock=mock, alle=alle
        )
        st.session_state["filter_run"] = run_state

    # Poll to completion inside this script run. ``join(timeout=...)`` instead
    # of a fixed ``sleep`` so the loop returns the moment the worker finishes
    # (a sleep tail would keep the script running under the AppTest timeout
    # even after the run is done).
    st.info(t("ui.dashboard.card_filter.running"))
    thread = run_state["thread"]
    progress_holder = run_state["progress_holder"]
    bar = st.progress(0.0)
    while thread.is_alive():
        _render_filter_progress(progress_holder, bar)
        thread.join(timeout=0.5)
    thread.join()
    _render_filter_progress(progress_holder, bar)

    st.session_state.pop("filter_run", None)
    _render_filter_result(run_state)


def _start_filter_thread(
    paths: ProjectPaths, db, config, codebuch, *, force_mock: bool, alle: bool
) -> dict:
    """Spawn the filter worker; return the shared {thread, progress, result} bag.

    The worker never touches Streamlit: the progress callback only writes into a
    plain holder, and the result (or exception) is captured in a holder dict.
    """
    progress_holder: dict[str, object] = {}
    result_holder: dict[str, object] = {}

    def on_progress(snapshot) -> None:  # snapshot: relevance.FilterProgress
        progress_holder["snapshot"] = snapshot

    def worker() -> None:
        try:
            result_holder["result"] = workflow.run_filter(
                db,
                config,
                codebuch,
                env=os.environ,
                progress=on_progress,
                force_mock=force_mock,
                alle=alle,
                log_dir=paths.log,
            )
        except Exception as exc:  # surfaced to the UI on the main thread
            result_holder["exception"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return {
        "thread": thread,
        "progress_holder": progress_holder,
        "result_holder": result_holder,
        "project": str(paths.db),
    }


def _render_filter_progress(progress_holder, bar) -> None:
    """Update the single progress bar from the shared FilterProgress snapshot."""
    snapshot = progress_holder.get("snapshot")
    if snapshot is None:
        return
    total = snapshot.total or 0
    fraction = snapshot.done / total if total else 0.0
    fraction = min(max(fraction, 0.0), 1.0)
    bar.progress(fraction, text=t("ui.dashboard.card_filter.running"))


def _render_filter_result(run_state) -> None:
    """Render the finished filter run: exception or the discarded/kept summary."""
    holder = run_state["result_holder"]
    exc = holder.get("exception")
    if exc is not None:
        st.error(str(exc))
        return
    result = holder.get("result")
    if result is None:
        return
    st.success(
        t(
            "ui.dashboard.card_filter.done",
            n_relevant=result.n_relevant,
            n_irrelevant=result.n_irrelevant,
        )
    )


# --------------------------------------------------------------------------- #
# Card 3 — Coding (background thread + polled progress)
# --------------------------------------------------------------------------- #
def _card_code(paths: ProjectPaths, db, config, codebuch, codebuch_err) -> None:
    with st.container(border=True):
        st.subheader(t("ui.dashboard.card_code.title"))

        if codebuch is None:
            st.error(t("ui.error.codebuch_invalid", message=codebuch_err or ""))
            return

        # Plan §8.5 strong recommendation (no hard gate): when nothing has been
        # coded yet and no pilot sample was ever drawn, point at the pilot page.
        pilot_csv = paths.ergebnisse / "pilotstichprobe.csv"
        if not pilot_csv.exists() and db.count_codings() == 0:
            st.info(t("ui.dashboard.code.pilot_hinweis"))

        _render_coder_table(db, coder_type="llm")
        _render_latest_run(db)

        n_seg = db.count_segments()
        if n_seg > 0:
            _render_cost_estimate(config, codebuch, n_seg)

        active = config.aktive_modelle()
        if not active:
            st.error(t("ui.dashboard.card_code.no_models"))
        elif n_seg == 0:
            st.info(t("ui.dashboard.card_code.no_segments"))
        else:
            _code_run_controls(paths, db, config, codebuch)

        # AC #3 messaging — always visible so users know interruption is safe.
        st.caption(t("ui.dashboard.card_code.hint_resume"))


def _render_coder_table(db, *, coder_type: str) -> None:
    """Per-coder valid/invalid coding counts for one coder type (llm here)."""
    rows = [
        r for r in db.coding_stats_by_coder() if r["type"] == coder_type
    ]
    if not rows:
        return
    frame = pd.DataFrame(
        [
            {
                # MISSING KEYS (reported): reuse the existing "Name" label for
                # the coder column; valid/invalid have no catalog key yet.
                t("ui.wizard.step5.name"): r["name"],
                t("ui.dashboard.card_code.col_valid"): r["n_valid"],
                t("ui.dashboard.card_code.col_invalid"): r["n_invalid"],
            }
            for r in rows
        ]
    )
    st.dataframe(frame, hide_index=True)


def _render_latest_run(db) -> None:
    """Show the status of the most recent run (if any)."""
    runs = db.list_runs(limit=1)
    if not runs:
        return
    run = runs[0]
    # MISSING KEY (reported): a wrapper for the latest-run status line.
    st.caption(
        t(
            "ui.dashboard.card_code.last_run",
            coder=run["coder_name"],
            status=run["status"],
        )
    )


def _render_cost_estimate(config, codebuch, n_segments: int) -> None:
    """Rough per-model cost estimate, reusing the wizard step-7 keys."""
    costs = coding.estimate_cost(config, codebuch, n_segments)
    if not costs:
        return
    st.caption(t("ui.wizard.step7.cost_header"))
    for name, eur in costs.items():
        st.caption(
            t("ui.wizard.step7.cost_row", model=name, eur=f"{eur:.4f}")
        )
    st.caption(t("ui.wizard.step7.cost_note"))


def _code_run_controls(paths: ProjectPaths, db, config, codebuch) -> None:
    """Start / poll / render the background coding run within one script run.

    A run started in this script run (or found still alive from a previous one)
    is polled to completion here: while the thread lives we redraw a progress
    bar per model; afterwards we clear the session entry and render the outcome.
    While a run is active the start button is hidden (double-start guard).
    """
    run_state = st.session_state.get("code_run")
    # Ignore a run bag owned by a different project (switched mid-run): fall
    # through to the start button here, but leave the foreign bag intact so its
    # own dashboard resumes polling when the user switches back.
    if run_state is not None and run_state.get("project") != str(paths.db):
        run_state = None

    if run_state is None:
        mock = st.checkbox(
            t("ui.dashboard.card_code.mock_toggle"), key="dash_code_mock"
        )
        resume = _is_resume(db)
        label = (
            t("ui.dashboard.card_code.resume")
            if resume
            else t("ui.dashboard.card_code.start")
        )
        if not st.button(label, key="dash_code_start"):
            return
        run_state = _start_code_thread(
            paths, db, config, codebuch, force_mock=mock
        )
        st.session_state["code_run"] = run_state

    # Poll to completion inside this script run.
    st.info(t("ui.dashboard.card_code.running"))
    thread = run_state["thread"]
    progress_dict = run_state["progress_dict"]
    bars: dict[str, st.delta_generator.DeltaGenerator] = {}
    while thread.is_alive():
        _render_progress(progress_dict, bars)
        time.sleep(0.5)
    thread.join()
    _render_progress(progress_dict, bars)

    st.session_state.pop("code_run", None)
    _render_code_result(run_state)


def _is_resume(db) -> bool:
    """Resume label applies once codings exist or the last run was interrupted."""
    if db.count_codings() > 0:
        return True
    runs = db.list_runs(limit=1)
    return bool(runs) and runs[0]["status"] in {"error", "stopped"}


def _start_code_thread(
    paths: ProjectPaths, db, config, codebuch, *, force_mock: bool
) -> dict:
    """Spawn the coding worker; return the shared {thread, progress, result} bag.

    The worker never touches Streamlit: the progress callback only writes into a
    plain dict, and the result (or exception) is captured in a holder dict.
    """
    codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
    progress_dict: dict[str, coding.CodingProgress] = {}
    result_holder: dict[str, object] = {}

    def on_progress(snapshot: coding.CodingProgress) -> None:
        progress_dict[snapshot.modell] = snapshot

    def worker() -> None:
        try:
            result_holder["result"] = workflow.run_code(
                db,
                config,
                codebuch,
                codebuch_raw=codebuch_raw,
                env=os.environ,
                progress=on_progress,
                force_mock=force_mock,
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


def _render_progress(progress_dict, bars) -> None:
    """Draw / update one progress bar per model from the shared snapshot dict."""
    for name, snapshot in list(progress_dict.items()):
        total = snapshot.total or 0
        fraction = snapshot.done / total if total else 0.0
        fraction = min(max(fraction, 0.0), 1.0)
        text = t(
            "ui.dashboard.card_code.progress",
            model=snapshot.modell,
            done=snapshot.done,
            total=snapshot.total,
            ok=snapshot.ok,
            invalid=snapshot.invalid,
        )
        if name not in bars:
            bars[name] = st.progress(0.0, text=text)
        bars[name].progress(fraction, text=text)


def _render_code_result(run_state) -> None:
    """Render the finished run: exception, pause per model, or success summary."""
    holder = run_state["result_holder"]
    exc = holder.get("exception")
    if exc is not None:
        st.error(str(exc))
        return

    result = holder.get("result")
    if result is None:
        return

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

    st.success(t("ui.dashboard.card_code.done"))
    for name, stats in result.stats.items():
        st.caption(
            t(
                "ui.dashboard.card_code.model_done",
                model=name,
                ok=stats["n_ok"],
                invalid=stats["n_invalid"],
                calls=stats["n_calls"],
                tokens=stats["tokens"],
                eur=f'{stats["kosten_eur"]:.4f}',
            )
        )


# --------------------------------------------------------------------------- #
# Card 4 — Manual review
# --------------------------------------------------------------------------- #
def _card_review(paths: ProjectPaths, db) -> None:
    with st.container(border=True):
        st.subheader(t("ui.dashboard.card_review.title"))

        # Human coding progress under the prompt version the ANALYSIS reports on:
        # the one whose hash matches the active codebook (workflow._resolve_pv),
        # never the unfiltered latest — a stability run or permuted-order pilot
        # creates higher-id prompt versions that hold no human codings, which
        # would otherwise make this card report zero human progress.
        pv = None
        if paths.codebuch_yaml.exists():
            codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
            pv, _ = workflow._resolve_pv(db, codebuch_raw)
        human_stats = (
            [r for r in db.coding_stats_by_coder(prompt_version_id=pv)
             if r["type"] == "human"]
            if pv is not None
            else []
        )
        n_codings = sum(
            (r["n_valid"] or 0) + (r["n_invalid"] or 0) for r in human_stats
        )
        n_coders = len(human_stats)
        st.caption(
            t("ui.dashboard.review.status", n=n_codings, k=n_coders)
        )
        _review_nav()


def _review_nav() -> None:
    """Navigation affordance to the blind-coding (review) page.

    Under ``app.py``'s ``st.navigation`` the concrete ``st.Page`` object is
    published in session state (``nav_pages["review"]``), so a real page link is
    rendered. When the dashboard is rendered outside that navigation (a focused
    test / standalone driver) the object is absent — we then just label the
    affordance and name the sidebar entry to open (M3_CONTRACT §7.3).
    """
    label = t("ui.dashboard.review.zur_seite")
    page = st.session_state.get("nav_pages", {}).get("review")
    if page is not None:
        st.page_link(page, label=label)
    else:
        st.caption(label)
        st.info(t("ui.pages.review"))


# --------------------------------------------------------------------------- #
# Card 5 — Analysis
# --------------------------------------------------------------------------- #
def _card_analyze(paths: ProjectPaths, db, config, codebuch, codebuch_err) -> None:
    with st.container(border=True):
        st.subheader(t("ui.dashboard.card_analyze.title"))
        st.caption(t("ui.dashboard.analyze.reports_hinweis"))

        if codebuch is None:
            st.error(t("ui.error.codebuch_invalid", message=codebuch_err or ""))
            return

        if not st.button(
            t("ui.dashboard.card_analyze.run"), key="dash_analyze_run"
        ):
            return

        codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
        with st.spinner():
            result = workflow.run_analyze(
                db,
                config,
                codebuch,
                codebuch_raw=codebuch_raw,
                ergebnisse=paths.ergebnisse,
            )

        for warning in result.warnings:
            st.warning(warning)

        for title, report in result.reports:
            st.subheader(title)
            st.caption(
                t(
                    "ui.dashboard.card_analyze.coders",
                    coder_group=report.coder_group,
                )
            )
            st.dataframe(_report_frame(report), hide_index=True)

        st.success(t("ui.dashboard.card_analyze.done"))
        for path in result.export_paths:
            st.write(str(path))


def _report_frame(report) -> pd.DataFrame:
    """Turn a ReliabilityReport into a per-variable display table (§6.12 labels)."""
    rows = []
    for result in report.per_variable.values():
        if result.alpha is None:
            alpha_txt = t("ui.dashboard.card_analyze.alpha_undefined")
        else:
            alpha_txt = f"{result.alpha:.3f}"
        if result.ci_low is not None and result.ci_high is not None:
            ci_txt = f"{result.ci_low:.3f}–{result.ci_high:.3f}"
        else:
            ci_txt = ""
        if result.percent_agreement is None:
            agreement_txt = ""
        else:
            agreement_txt = f"{result.percent_agreement:.3f}"
        rows.append(
            {
                t("ui.dashboard.card_analyze.col_variable"): result.variable,
                t("ui.dashboard.card_analyze.col_messniveau"): result.messniveau,
                t("ui.dashboard.card_analyze.col_alpha"): alpha_txt,
                t("ui.dashboard.card_analyze.col_ci"): ci_txt,
                t("ui.dashboard.card_analyze.col_agreement"): agreement_txt,
                t("ui.dashboard.card_analyze.col_n"): result.n_units,
            }
        )
    return pd.DataFrame(rows)
