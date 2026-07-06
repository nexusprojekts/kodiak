"""Blind-coding page: the guided card flow (plan §8.6, M3_CONTRACT §7.4).

One segment per card. A human coder picks one category per codebook variable
without ever seeing any model output — this page is the blindness firewall:

* it **never** queries, imports, or displays anything derived from LLM codings
  (no model names, no labels, no dissent info, no stratum). Only the human
  coder's own codings and notes are read back (M3_CONTRACT §0 "Blindness");
* per-click persistence lands in the DB via :mod:`kodiak.workflow`, so pause and
  resume come straight from stored rows — ``review_pos`` is the only navigation
  state kept in the session.

The category buttons of the *active* variable (first one still lacking a value)
carry a keyboard shortcut prefix ``"{key} · {label}"``; a tiny best-effort
keydown listener clicks the matching button. The mouse always works.
"""

from __future__ import annotations

import html
from collections import defaultdict

import streamlit as st
import streamlit.components.v1 as components

from kodiak import workflow
from kodiak.config import KodiakError, ProjectPaths
from kodiak.i18n import t
from kodiak.ui import state

# Separator between a shortcut key and the category label on active buttons.
# Kept in sync with the keyboard listener's prefix match below (U+00B7).
_SEP = " · "

# Characters of context shown on each side of the segment in the doc expander.
_CONTEXT_RADIUS = 500

# Session keys owned by this page.
_KEY_CODER = "review_coder"
_KEY_POS = "review_pos"
# One-shot flash carrying the draw confirmation + warnings across the rerun that
# switches the no-sample screen to the coding screen (a plain rerun would discard
# elements emitted in the click handler, hiding the sample-drawn feedback).
_KEY_DRAW_MSG = "review_draw_msg"


# --------------------------------------------------------------------------- #
# Page entry
# --------------------------------------------------------------------------- #
def render(paths: ProjectPaths) -> None:
    """Render the blind-coding card flow for the open project."""
    st.title(t("ui.review.titel"))
    st.caption(t("ui.review.intro"))

    # 1. Config + codebook + prompt version (all needed before anything else).
    config, config_err = state.load_config_safe(paths)
    if config is None:
        st.error(config_err or "")
        return
    codebuch, codebuch_err = state.load_codebuch_safe(paths)
    if codebuch is None:
        st.error(codebuch_err or "")
        return

    db = state.get_db(paths)
    codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
    try:
        pv = workflow.ensure_prompt_version(db, codebuch_raw)
    except KodiakError as exc:
        st.error(str(exc))
        return

    # The codebook sidebar is a permanent reference on every screen.
    _render_sidebar_codebuch(codebuch)

    # 2. Blindness warning (shown while the session has revealed model labels).
    if state.labels_were_seen():
        st.warning(t("ui.review.warn_blind"))

    # A just-drawn sample's confirmation + warnings, surfaced after the rerun.
    _flash_draw_message()

    # 3. Sample: draw it if none exists, otherwise offer the redraw hint.
    try:
        items = workflow.load_review_sample(paths.ergebnisse)
    except KodiakError:
        items = None
    if not items:
        _render_no_sample(paths, db, config, codebuch)
        return
    _render_redraw_hint(paths)

    # 4. Coder start screen until a coder is chosen for this session.
    coder_name = st.session_state.get(_KEY_CODER)
    if not coder_name:
        _render_coder_start(db, codebuch, items, pv)
        return

    # Recompute the coder's session from the DB every render (pause/resume: the
    # order is stable per coder, ``done`` reflects the stored rows).
    review = workflow.start_review(
        db, codebuch, coder_name=coder_name, items=items, prompt_version_id=pv
    )

    _render_progress(review)

    # 9 (completion). Every drawn segment is fully coded.
    if review.total and len(review.done) >= review.total:
        st.success(t("ui.review.fertig", total=review.total))
        return

    _render_card(db, codebuch, review, pv)


# --------------------------------------------------------------------------- #
# Sample handling
# --------------------------------------------------------------------------- #
def _render_no_sample(paths: ProjectPaths, db, config, codebuch) -> None:
    """Step 3 (missing sample): info + a single draw button.

    The confirmation and warnings are stashed in a one-shot session flash and
    shown after the rerun (which switches this screen to the coding screen), so
    they are not lost when the drawn sample makes this branch disappear.
    """
    st.info(t("ui.review.keine_pruefliste"))
    if not st.button(t("ui.review.ziehen"), key="review_draw"):
        return
    try:
        result = workflow.draw_review_sample(
            db, config, codebuch, ergebnisse=paths.ergebnisse
        )
    except KodiakError as exc:
        st.error(str(exc))
        return
    st.session_state[_KEY_DRAW_MSG] = {
        "success": t(
            "ui.review.gezogen",
            n_zufall=result.n_zufall,
            n_dissens=result.n_dissens,
            path=result.path,
        ),
        "warnings": list(result.warnings),
    }
    st.rerun()


def _flash_draw_message() -> None:
    """Show and clear a pending draw confirmation + warnings, if any."""
    message = st.session_state.pop(_KEY_DRAW_MSG, None)
    if not message:
        return
    st.success(message["success"])
    for warning in message["warnings"]:
        st.warning(warning)


def _render_redraw_hint(paths: ProjectPaths) -> None:
    """Step 3 (sample present): redraw guidance, tucked into an expander.

    No redraw button — deleting ``pruefliste.csv`` is the deliberate manual
    gesture, only safe before anyone has coded (M3_CONTRACT §7.4 step 3). The
    expander reuses ``ui.review.ziehen`` as its title (no dedicated key exists).
    """
    with st.expander(t("ui.review.ziehen"), expanded=False):
        st.caption(
            t("ui.review.redraw_hint", path=paths.ergebnisse / "pruefliste.csv")
        )


# --------------------------------------------------------------------------- #
# Coder start screen (step 4)
# --------------------------------------------------------------------------- #
def _render_coder_start(db, codebuch, items, pv: int) -> None:
    """Pick an existing human coder or name a new one, then start the session."""
    existing = [r["name"] for r in db.list_coders(type="human")]
    options = ["—", *existing]
    selected = st.selectbox(
        t("ui.review.coder_label"), options, key="review_coder_select"
    )
    new_name = st.text_input(t("ui.review.coder_neu"), key="review_coder_new")

    if not st.button(t("ui.review.start"), key="review_start"):
        return
    name = new_name.strip() or (selected if selected in existing else "")
    if not name:
        return
    review = workflow.start_review(
        db, codebuch, coder_name=name, items=items, prompt_version_id=pv
    )
    st.session_state[_KEY_CODER] = name
    st.session_state[_KEY_POS] = _first_undone(review)
    st.rerun()


# --------------------------------------------------------------------------- #
# Card (steps 5–9)
# --------------------------------------------------------------------------- #
def _render_progress(review) -> None:
    """Step 5 (progress bar + position line)."""
    total = review.total or 1
    st.progress(len(review.done) / total)
    st.caption(
        t("ui.review.fortschritt", done=len(review.done), total=review.total)
    )


def _render_card(db, codebuch, review, pv: int) -> None:
    """Render the current segment card: context, text, buttons, notes, nav."""
    pos = st.session_state.get(_KEY_POS)
    if pos is None:
        pos = _first_undone(review)
    pos = max(0, min(pos, review.total - 1))
    st.session_state[_KEY_POS] = pos

    st.caption(t("ui.review.segment_pos", i=pos + 1, total=review.total))

    segment_id = review.order[pos]
    segment = db.get_segment(segment_id)
    document = db.get_document(int(segment["document_id"]))

    _render_context(segment, document)
    _render_segment_text(segment["text"])

    saved = _saved_values(db, review.coder_id, pv, segment_id)
    active_var = _active_variable(codebuch, saved)
    run_id = _run_id(db, review.coder_id, pv)

    # Step 6: category buttons; only the active variable carries shortcut prefixes.
    for var in codebuch.variablen:
        _render_variable(
            db, codebuch, review, pv, run_id, segment_id, var, saved, active_var
        )

    # Step 7: best-effort keyboard shortcuts for the active variable.
    _render_keyboard(active_var)
    st.caption(t("ui.review.tastatur"))

    # Step 8: comment / uncertain / find notes.
    _render_notes(db, review.coder_id, pv, segment_id)

    # Step 9: free movement across the sample (corrections + late notes).
    _render_nav(review, pos)


def _render_context(segment, document) -> None:
    """Step 5 (collapsed): ±500 chars of the document around the segment.

    Renders the segment itself in bold; guards missing char offsets by showing
    only the title/date. Every part is HTML-escaped (segment texts are untrusted).
    """
    with st.expander(t("ui.review.kontext"), expanded=False):
        title = document["title"] or ""
        date = document["date"] or ""
        header = html.escape(title)
        if date:
            header = f"{header} · {html.escape(date)}" if header else html.escape(date)
        if header:
            st.markdown(f"**{header}**")

        char_start = segment["char_start"]
        char_end = segment["char_end"]
        if char_start is None or char_end is None:
            return
        text = document["text"] or ""
        start = max(0, char_start - _CONTEXT_RADIUS)
        end = min(len(text), char_end + _CONTEXT_RADIUS)
        before = html.escape(text[start:char_start])
        middle = html.escape(text[char_start:char_end])
        after = html.escape(text[char_end:end])
        st.markdown(
            f'<div style="white-space:pre-wrap">{before}'
            f"<strong>{middle}</strong>{after}</div>",
            unsafe_allow_html=True,
        )


def _render_segment_text(text: str) -> None:
    """Step 5: the segment text in a prominent, pre-wrapped, escaped container."""
    safe = html.escape(text)
    st.markdown(
        '<div style="font-size:1.3rem; line-height:1.6; white-space:pre-wrap; '
        "padding:1rem 1.2rem; margin:0.5rem 0; border-radius:0.6rem; "
        'border:1px solid rgba(128,128,128,0.35);">'
        f"{safe}</div>",
        unsafe_allow_html=True,
    )


def _render_variable(
    db, codebuch, review, pv, run_id, segment_id, var, saved, active_var
) -> None:
    """Render one variable's category buttons (step 6)."""
    st.markdown(f"**{var.name}**")
    is_active = var.name == active_var
    saved_val = saved.get(var.name)
    cols = st.columns(len(var.kategorien))
    for idx, kat in enumerate(var.kategorien):
        wert = str(kat.wert)
        shortcut = wert if var.typ == "ordinal" else str(idx + 1)
        label = f"{shortcut}{_SEP}{kat.label}" if is_active else kat.label
        clicked = cols[idx].button(
            label,
            key=f"review_btn_{var.name}_{idx}",
            help=kat.definition,
            type="primary" if saved_val == wert else "secondary",
        )
        if clicked:
            _pick(db, codebuch, review, pv, run_id, segment_id, var.name, wert)


def _pick(db, codebuch, review, pv, run_id, segment_id, variable, value) -> None:
    """Persist a category pick; auto-advance once the segment is complete."""
    workflow.save_human_value(
        db,
        codebuch,
        coder_id=review.coder_id,
        run_id=run_id,
        prompt_version_id=pv,
        segment_id=segment_id,
        variable=variable,
        value=value,
    )
    saved = _saved_values(db, review.coder_id, pv, segment_id)
    if set(codebuch.variablen_namen()) <= set(saved):
        done = _done_ids(db, codebuch, review.coder_id, pv)
        pos = st.session_state.get(_KEY_POS, 0)
        st.session_state[_KEY_POS] = _next_undone(review.order, done, pos)
        st.toast(t("ui.review.saved"))
    st.rerun()


def _render_keyboard(active_var) -> None:
    """Step 7: click the button whose text starts with the pressed key + sep.

    Best-effort vanilla JS on the parent document; only the active variable's
    buttons carry a prefix, so the match is unambiguous. Untestable in AppTest —
    the mouse path always works and is what the tests exercise.
    """
    if active_var is None:
        return
    script = """
    <script>
    (function () {
      const doc = window.parent.document;
      if (window.__kodiakKbd) {
        doc.removeEventListener("keydown", window.__kodiakKbd);
      }
      function handler(e) {
        const tag = (e.target && e.target.tagName) || "";
        if (/INPUT|TEXTAREA|SELECT/.test(tag)) return;
        if (!e.key || e.metaKey || e.ctrlKey || e.altKey) return;
        const prefix = e.key + " \\u00b7 ";
        const buttons = doc.querySelectorAll("button");
        for (const b of buttons) {
          if ((b.innerText || "").trim().startsWith(prefix)) {
            b.click();
            e.preventDefault();
            return;
          }
        }
      }
      window.__kodiakKbd = handler;
      doc.addEventListener("keydown", handler);
    })();
    </script>
    """
    components.html(script, height=0)


def _render_notes(db, coder_id, pv, segment_id) -> None:
    """Step 8: segment comment, uncertain flag, and out-of-sample finds."""
    # --- Comment -> rationale on all of this coder's codings for the segment. ---
    comment_key = f"review_comment_{segment_id}"
    if comment_key not in st.session_state:
        st.session_state[comment_key] = _existing_comment(db, coder_id, pv, segment_id)
    comment = st.text_area(t("ui.review.kommentar"), key=comment_key)
    if st.button(t("ui.review.kommentar_speichern"), key=f"review_comment_save_{segment_id}"):
        workflow.save_segment_comment(
            db,
            coder_id=coder_id,
            prompt_version_id=pv,
            segment_id=segment_id,
            comment=comment or None,
        )
        st.toast(t("ui.review.kommentar_gespeichert"))
        st.rerun()

    # --- Uncertain flag: existence of an 'unsicher' note by this coder. ---
    unsicher_notes = db.list_notizen(
        segment_id=segment_id, coder_id=coder_id, typ="unsicher"
    )
    has_unsicher = bool(unsicher_notes)
    unsicher_key = f"review_unsicher_{segment_id}"
    if unsicher_key not in st.session_state:
        st.session_state[unsicher_key] = has_unsicher
    checked = st.checkbox(t("ui.review.unsicher"), key=unsicher_key)
    if checked != has_unsicher:
        if checked:
            db.add_notiz(segment_id=segment_id, coder_id=coder_id, typ="unsicher")
        else:
            for note in unsicher_notes:
                db.delete_notiz(int(note["id"]))
        st.rerun()

    # --- Find: a relevant passage outside the drawn sample. ---
    fund_key = f"review_fund_{segment_id}"
    fund_text = st.text_input(t("ui.review.fund_label"), key=fund_key)
    if st.button(t("ui.review.fund_senden"), key=f"review_fund_send_{segment_id}"):
        if fund_text.strip():
            db.add_notiz(
                segment_id=segment_id,
                coder_id=coder_id,
                typ="fund",
                text=fund_text.strip(),
            )
            st.toast(t("ui.review.fund_gespeichert"))
            st.rerun()

    for note in db.list_notizen(segment_id=segment_id, coder_id=coder_id, typ="fund"):
        left, right = st.columns([4, 1])
        left.write(note["text"])
        if right.button(
            t("ui.review.notiz_loeschen"), key=f"review_fund_del_{note['id']}"
        ):
            db.delete_notiz(int(note["id"]))
            st.rerun()


def _render_nav(review, pos: int) -> None:
    """Step 9: bounds-clamped free movement across the sample."""
    back, forward = st.columns(2)
    if back.button(t("ui.common.back"), key="review_back", disabled=pos <= 0):
        st.session_state[_KEY_POS] = max(0, pos - 1)
        st.rerun()
    if forward.button(
        t("ui.common.next"), key="review_next", disabled=pos >= review.total - 1
    ):
        st.session_state[_KEY_POS] = min(review.total - 1, pos + 1)
        st.rerun()


# --------------------------------------------------------------------------- #
# Sidebar codebook (step 10)
# --------------------------------------------------------------------------- #
def _render_sidebar_codebuch(codebuch) -> None:
    """Permanent codebook reference in the sidebar (first variable expanded)."""
    st.sidebar.header(t("ui.review.codebuch_titel"))
    for i, var in enumerate(codebuch.variablen):
        with st.sidebar.expander(var.name, expanded=(i == 0)):
            if var.beschreibung:
                st.markdown(var.beschreibung)
            for kat in var.kategorien:
                st.markdown(f"**{kat.label}** ({kat.wert})")
                if kat.definition:
                    st.markdown(kat.definition)
                if kat.abgrenzung:
                    st.markdown(f"{t('ui.review.abgrenzung')}: {kat.abgrenzung}")
                if kat.beispiele.positiv:
                    st.markdown(f"{t('ui.review.beispiele_pos')}:")
                    for example in kat.beispiele.positiv:
                        st.markdown(f"- {example}")
                if kat.beispiele.negativ:
                    st.markdown(f"{t('ui.review.beispiele_neg')}:")
                    for example in kat.beispiele.negativ:
                        st.markdown(f"- {example}")


# --------------------------------------------------------------------------- #
# Pure helpers (no Streamlit, no LLM data)
# --------------------------------------------------------------------------- #
def _saved_values(db, coder_id: int, pv: int, segment_id: int) -> dict[str, str]:
    """This coder's valid values for one segment: ``{variable: value}``."""
    out: dict[str, str] = {}
    for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv):
        if int(c["segment_id"]) == segment_id and int(c["valid"]) == 1:
            out[c["variable"]] = c["value"]
    return out


def _active_variable(codebuch, saved: dict[str, str]) -> str | None:
    """First codebook variable lacking a saved value (``None`` if all set)."""
    for var in codebuch.variablen:
        if var.name not in saved:
            return var.name
    return None


def _existing_comment(db, coder_id: int, pv: int, segment_id: int) -> str:
    """First non-``None`` rationale of this coder on the segment (else ``""``)."""
    for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv):
        if int(c["segment_id"]) == segment_id and c["rationale"] is not None:
            return c["rationale"]
    return ""


def _done_ids(db, codebuch, coder_id: int, pv: int) -> set[int]:
    """Segment ids this coder has valid values for on every codebook variable."""
    var_names = set(codebuch.variablen_namen())
    coded: dict[int, set[str]] = defaultdict(set)
    for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv):
        if int(c["valid"]) == 1:
            coded[int(c["segment_id"])].add(c["variable"])
    return {sid for sid, vs in coded.items() if var_names <= vs}


def _first_undone(review) -> int:
    """Index of the first not-yet-done segment in the coder's order (else 0)."""
    return next(
        (i for i, sid in enumerate(review.order) if sid not in review.done), 0
    )


def _next_undone(order: list[int], done: set[int], current: int) -> int:
    """Next index after ``current`` whose segment is not done (wraps around)."""
    n = len(order)
    for step in range(1, n + 1):
        i = (current + step) % n
        if order[i] not in done:
            return i
    return current


def _run_id(db, coder_id: int, pv: int) -> int:
    """Cached singleton ``blind-ui`` run id for ``(coder, pv)`` (per session)."""
    key = f"review_run_id::{coder_id}::{pv}"
    run_id = st.session_state.get(key)
    if run_id is None:
        run_id = workflow.review_run_id(db, coder_id=coder_id, prompt_version_id=pv)
        st.session_state[key] = run_id
    return run_id
