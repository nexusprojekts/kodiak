"""AppTest coverage for the blind-coding card flow (M3_CONTRACT §7.4, §10).

These tests drive the real page through ``streamlit.testing.v1.AppTest``:

* no sample yet → info + draw button; drawing writes ``pruefliste.csv`` and
  surfaces the small-corpus warnings;
* a coder-start screen leads into a card that shows the segment text and the
  category buttons, with the keyboard-shortcut prefix on the *active* variable;
* clicking a button persists a human coding; completing every variable of a
  segment auto-advances to the next one;
* the comment lands on the coder's ``rationale``; the uncertain flag and finds
  create/delete ``notizen`` rows;
* the completion screen appears once everything is coded;
* the blindness warning shows when model labels were seen this session;
* a distinctively named LLM coder never leaks into the rendered page;
* progress and order survive a fresh session (pause/resume from the DB).

Everything runs offline on the tiny ``examples/`` corpus (no coding needed), so
the tests are fast. Language is pinned to EN by the autouse conftest fixture.
"""

from __future__ import annotations

import html
import shutil
from pathlib import Path

from streamlit.testing.v1 import AppTest

from kodiak import workflow
from kodiak.config import (
    RELEVANZ_VARIABLE,
    Config,
    ImportConfig,
    ModellConfig,
    ProjektConfig,
    PruefungConfig,
    RelevanzfilterConfig,
    init_project,
    load_codebuch,
    load_config,
    project_paths,
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.ui.review import _SEP

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLES = _REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Project fixture (built programmatically, seeded via the workflow layer)
# --------------------------------------------------------------------------- #
def _prepare_project(tmp_path: Path, *, min_n: int = 3):
    """Create a prepared project (config + codebook + example data) under tmp.

    ``min_n`` fixes the review sample size (drawn as the absolute
    ``stichprobe_min_n``, percentage 0), so each test controls how many segments
    the sample holds. The example corpus is imported and segmented through the
    workflow layer; the seeding connection is closed again.
    """
    root = tmp_path / "projekte" / "beispiel"
    paths = init_project(str(root))

    shutil.copy(
        _EXAMPLES / "beispiel_daten.csv", paths.eingang / "beispiel_daten.csv"
    )
    shutil.copy(_EXAMPLES / "beispiel_codebuch.yaml", paths.codebuch_yaml)

    config = Config(
        sprache="en",
        projekt=ProjektConfig(name="beispiel", beschreibung="original text"),
        import_=ImportConfig(
            importer="generic_csv",
            params={
                "datei": "daten/eingang/beispiel_daten.csv",
                "spalten": {
                    "id": "id",
                    "text": "text",
                    "datum": "datum",
                    "meta": ["quelle"],
                },
            },
        ),
        modelle=[ModellConfig(name="mock-a", provider="mock")],
        pruefung=PruefungConfig(stichprobe_prozent=0.0, stichprobe_min_n=min_n),
    )
    save_config(config, paths.config_yaml)

    db = Database(paths.db)
    db.init_schema()
    try:
        workflow.run_import(db, config, project_dir=paths.root)
        workflow.run_segment(db, config)
    finally:
        db.close()
    return paths


def _prepare_filter_project(tmp_path: Path, *, min_n: int = 3):
    """Like ``_prepare_project`` but with the relevance filter active.

    All segments are marked relevant (via ``db.set_relevance``) so the review
    sample can be drawn (``offen`` must be 0), and the drawn sample is written.
    Each card in the review flow then opens with the relevance question.
    """
    root = tmp_path / "projekte" / "beispiel"
    paths = init_project(str(root))

    shutil.copy(
        _EXAMPLES / "beispiel_daten.csv", paths.eingang / "beispiel_daten.csv"
    )
    shutil.copy(_EXAMPLES / "beispiel_codebuch.yaml", paths.codebuch_yaml)

    config = Config(
        sprache="en",
        projekt=ProjektConfig(name="beispiel", beschreibung="original text"),
        import_=ImportConfig(
            importer="generic_csv",
            params={
                "datei": "daten/eingang/beispiel_daten.csv",
                "spalten": {
                    "id": "id",
                    "text": "text",
                    "datum": "datum",
                    "meta": ["quelle"],
                },
            },
        ),
        modelle=[ModellConfig(name="mock-a", provider="mock")],
        pruefung=PruefungConfig(stichprobe_prozent=0.0, stichprobe_min_n=min_n),
        relevanzfilter=RelevanzfilterConfig(
            aktiv=True, methode="schlagwoerter", schlagwoerter=["a"]
        ),
    )
    save_config(config, paths.config_yaml)

    db = Database(paths.db)
    db.init_schema()
    try:
        workflow.run_import(db, config, project_dir=paths.root)
        workflow.run_segment(db, config)
        for row in db.iter_segments():
            db.set_relevance(
                segment_id=int(row["id"]), relevant=True, source="schlagwort"
            )
        workflow.draw_review_sample(
            db, config, load_codebuch(paths.codebuch_yaml), ergebnisse=paths.ergebnisse
        )
    finally:
        db.close()
    return paths


def _open(paths) -> Database:
    db = Database(paths.db)
    db.init_schema()
    return db


def _pv(paths) -> int:
    db = _open(paths)
    try:
        return workflow.ensure_prompt_version(
            db, paths.codebuch_yaml.read_text(encoding="utf-8")
        )
    finally:
        db.close()


def _draw_sample(paths) -> None:
    """Draw the review sample (writes ``pruefliste.csv``) via the workflow."""
    db = _open(paths)
    try:
        workflow.draw_review_sample(
            db,
            load_config(paths.config_yaml),
            load_codebuch(paths.codebuch_yaml),
            ergebnisse=paths.ergebnisse,
        )
    finally:
        db.close()


def _order_for(paths, coder_name: str) -> list[int]:
    db = _open(paths)
    try:
        codebuch = load_codebuch(paths.codebuch_yaml)
        pv = workflow.ensure_prompt_version(
            db, paths.codebuch_yaml.read_text(encoding="utf-8")
        )
        items = workflow.load_review_sample(paths.ergebnisse)
        return workflow.start_review(
            db, codebuch, coder_name=coder_name, items=items, prompt_version_id=pv
        ).order
    finally:
        db.close()


def _code_everything(paths, coder_name: str) -> int:
    """Fully code every sampled segment for ``coder_name``; return sample size."""
    db = _open(paths)
    try:
        codebuch = load_codebuch(paths.codebuch_yaml)
        pv = workflow.ensure_prompt_version(
            db, paths.codebuch_yaml.read_text(encoding="utf-8")
        )
        items = workflow.load_review_sample(paths.ergebnisse)
        review = workflow.start_review(
            db, codebuch, coder_name=coder_name, items=items, prompt_version_id=pv
        )
        run_id = workflow.review_run_id(
            db, coder_id=review.coder_id, prompt_version_id=pv
        )
        for sid in review.order:
            for var in codebuch.variablen:
                workflow.save_human_value(
                    db,
                    codebuch,
                    coder_id=review.coder_id,
                    run_id=run_id,
                    prompt_version_id=pv,
                    segment_id=sid,
                    variable=var.name,
                    value=var.erlaubte_werte_str()[0],
                )
        return review.total
    finally:
        db.close()


def _seed_llm_coder(paths, name: str) -> None:
    """Insert an LLM coder with one coding — must never surface on the page."""
    db = _open(paths)
    try:
        pv = workflow.ensure_prompt_version(
            db, paths.codebuch_yaml.read_text(encoding="utf-8")
        )
        coder_id = db.get_or_create_coder(type="llm", name=name)
        run_id = db.create_run(coder_id=coder_id, prompt_version_id=pv)
        db.finish_run(run_id, status="ok", stats={})
        seg_id = int(next(iter(db.iter_segments()))["id"])
        db.insert_coding(
            segment_id=seg_id,
            coder_id=coder_id,
            run_id=run_id,
            prompt_version_id=pv,
            variable="haltung",
            value="0",
            quotes=[],
            rationale="modell reasoning",
            raw_response="",
            valid=True,
            error=None,
            repeat_index=0,
        )
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# AppTest helpers
# --------------------------------------------------------------------------- #
def _review_driver(root_str, mark_seen=False):
    from pathlib import Path

    from kodiak.config import project_paths
    from kodiak.ui import review, state

    if mark_seen:
        state.mark_labels_seen()
    review.render(project_paths(Path(root_str)))


def _app(paths, *, mark_seen: bool = False) -> AppTest:
    return AppTest.from_function(
        _review_driver, default_timeout=30, args=(str(paths.root), mark_seen)
    )


def _by_key(elements, key: str):
    for element in elements:
        if getattr(element, "key", None) == key:
            return element
    raise AssertionError(f"no element with key {key!r}")


def _by_label(elements, label: str):
    for element in elements:
        if getattr(element, "label", None) == label:
            return element
    raise AssertionError(f"no element labelled {label!r}")


def _button_prefixed(at: AppTest, prefix: str):
    for element in at.button:
        if str(getattr(element, "label", "")).startswith(prefix):
            return element
    raise AssertionError(f"no button starting with {prefix!r}: "
                         f"{[b.label for b in at.button]}")


def _start_coder(at: AppTest, name: str) -> None:
    _by_label(at.text_input, t("ui.review.coder_neu")).set_value(name)
    _by_key(at.button, "review_start").set_value(True)
    at.run()


def _all_text(at: AppTest) -> str:
    chunks: list[str] = []
    for attr in (
        "title", "header", "subheader", "markdown", "caption", "text",
        "code", "info", "warning", "success", "error", "metric",
    ):
        for element in getattr(at, attr, []):
            value = getattr(element, "value", None)
            if value is not None:
                chunks.append(str(value))
    for element in getattr(at, "button", []):
        chunks.append(str(getattr(element, "label", "")))
    for attr in ("text_input", "text_area", "selectbox", "checkbox"):
        for element in getattr(at, attr, []):
            chunks.append(str(getattr(element, "label", "")))
            value = getattr(element, "value", None)
            if value is not None:
                chunks.append(str(value))
    return "\n".join(chunks)


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
def test_no_sample_shows_info_and_draw_writes_pruefliste(tmp_path):
    paths = _prepare_project(tmp_path, min_n=3)

    at = _app(paths)
    at.run()
    assert not at.exception
    assert t("ui.review.keine_pruefliste") in [i.value for i in at.info]

    _by_key(at.button, "review_draw").set_value(True)
    at.run()
    assert not at.exception

    # The check list was written and the small-corpus warnings surfaced.
    assert (paths.ergebnisse / "pruefliste.csv").exists()
    assert t("workflow.review.warn_few_humans") in [w.value for w in at.warning]
    assert any(s.value.startswith("Sample drawn") for s in at.success)


def test_coder_start_and_card_show_text_and_shortcuts(tmp_path):
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)

    at = _app(paths)
    at.run()
    assert not at.exception
    # Coder-start screen: the "who is coding" selectbox is present.
    assert any(sb.label == t("ui.review.coder_label") for sb in at.selectbox)

    _start_coder(at, "anna")
    assert not at.exception

    # The card shows the first segment's text (escaped) in a markdown container.
    seg_id = _order_for(paths, "anna")[0]
    db = _open(paths)
    try:
        seg_text = db.get_segment(seg_id)["text"]
    finally:
        db.close()
    joined = "\n".join(m.value for m in at.markdown)
    assert html.escape(seg_text) in joined

    # Active variable (haltung, ordinal) carries the ordinal-value shortcut.
    assert _button_prefixed(at, f"0{_SEP}") is not None
    # The non-active variable (fokus) button is plain (no prefix).
    labels = [b.label for b in at.button]
    assert "Produktivität & Arbeitsweise" in labels


def test_button_click_saves_and_auto_advances(tmp_path):
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")

    # Pick the ordinal variable (haltung -> value "0"): not complete yet.
    _button_prefixed(at, f"0{_SEP}").set_value(True)
    at.run()
    assert not at.exception
    # Pick the nominal variable (fokus -> position 1 -> produktivitaet): complete.
    _button_prefixed(at, f"1{_SEP}").set_value(True)
    at.run()
    assert not at.exception

    pv = _pv(paths)
    db = _open(paths)
    try:
        coder_id = db.get_or_create_coder(type="human", name="anna")
        rows = [
            r for r in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv)
            if int(r["valid"]) == 1
        ]
    finally:
        db.close()
    assert len(rows) == 2
    assert {r["variable"]: r["value"] for r in rows} == {
        "haltung": "0", "fokus": "produktivitaet"
    }
    assert len({int(r["segment_id"]) for r in rows}) == 1  # same segment
    # Completing every variable advanced the position pointer.
    assert at.session_state["review_pos"] == 1


def test_comment_and_notes_roundtrip(tmp_path):
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")

    # A coding must exist before a comment (rationale) has a row to land on.
    _button_prefixed(at, f"0{_SEP}").set_value(True)
    at.run()

    # Save a comment -> rationale on the coder's rows.
    _by_label(at.text_area, t("ui.review.kommentar")).set_value("needs a second look")
    _by_label(at.button, t("ui.review.kommentar_speichern")).set_value(True)
    at.run()
    assert not at.exception

    pv = _pv(paths)
    db = _open(paths)
    try:
        coder_id = db.get_or_create_coder(type="human", name="anna")
        rationales = {
            r["rationale"]
            for r in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv)
        }
        assert "needs a second look" in rationales

        # Toggle the uncertain flag -> an 'unsicher' note appears.
        _by_label(at.checkbox, t("ui.review.unsicher")).set_value(True)
        at.run()
        assert not at.exception
        assert db.list_notizen(coder_id=coder_id, typ="unsicher")

        # Report a find -> a 'fund' note appears.
        _by_label(at.text_input, t("ui.review.fund_label")).set_value("see para 3")
        _by_label(at.button, t("ui.review.fund_senden")).set_value(True)
        at.run()
        assert not at.exception
        funds = db.list_notizen(coder_id=coder_id, typ="fund")
        assert len(funds) == 1

        # Delete the find -> it is gone.
        _by_label(at.button, t("ui.review.notiz_loeschen")).set_value(True)
        at.run()
        assert not at.exception
        assert not db.list_notizen(coder_id=coder_id, typ="fund")
    finally:
        db.close()


def test_comment_before_any_coding_warns_and_persists_nothing(tmp_path):
    """F08/F31: saving a comment before any category is coded must not silently
    succeed. The rationale rides on a coding row that does not exist yet, so the
    UI warns and nothing is written (no misleading "saved" confirmation)."""
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")

    # Type + save a comment WITHOUT picking any category first.
    _by_label(at.text_area, t("ui.review.kommentar")).set_value("note before coding")
    _by_label(at.button, t("ui.review.kommentar_speichern")).set_value(True)
    at.run()
    assert not at.exception

    # (a) The coder is warned that a category must be coded first.
    assert t("ui.review.kommentar_kein_coding") in [w.value for w in at.warning]
    # The success confirmation must not have fired.
    assert t("ui.review.kommentar_gespeichert") not in [s.value for s in at.success]

    # (b) Nothing reached the DB — no coding row for this coder at all.
    pv = _pv(paths)
    db = _open(paths)
    try:
        coder_id = db.get_or_create_coder(type="human", name="anna")
        rows = list(db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv))
        assert rows == []
    finally:
        db.close()


def test_comment_before_relevance_warns_when_filter_active(tmp_path):
    """F31 (filter-on): with the relevance filter active, saving a comment before
    the relevance question is answered (no coding row yet) warns and persists
    nothing."""
    paths = _prepare_filter_project(tmp_path, min_n=3)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")

    # Save a comment before answering the relevance question (no j/n click).
    _by_label(at.text_area, t("ui.review.kommentar")).set_value("premature note")
    _by_label(at.button, t("ui.review.kommentar_speichern")).set_value(True)
    at.run()
    assert not at.exception

    assert t("ui.review.kommentar_kein_coding") in [w.value for w in at.warning]

    pv = _pv(paths)
    db = _open(paths)
    try:
        coder_id = db.get_or_create_coder(type="human", name="anna")
        rows = list(db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv))
        assert rows == []
    finally:
        db.close()


def test_completion_screen_after_full_coding(tmp_path):
    paths = _prepare_project(tmp_path, min_n=2)
    _draw_sample(paths)
    total = _code_everything(paths, "anna")

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")
    assert not at.exception

    assert t("ui.review.fertig", total=total) in [s.value for s in at.success]


def test_warn_blind_shown_when_labels_seen(tmp_path):
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)

    at = _app(paths, mark_seen=True)
    at.run()
    assert not at.exception
    assert t("ui.review.warn_blind") in [w.value for w in at.warning]


def test_llm_coder_name_never_appears(tmp_path):
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)
    _seed_llm_coder(paths, "modell-xyz-9000")

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")
    assert not at.exception

    assert "modell-xyz-9000" not in _all_text(at)


def test_pause_resume_preserves_progress_and_order(tmp_path):
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)

    # Session 1: code the first segment fully.
    at1 = _app(paths)
    at1.run()
    _start_coder(at1, "bob")
    _button_prefixed(at1, f"0{_SEP}").set_value(True)
    at1.run()
    _button_prefixed(at1, f"1{_SEP}").set_value(True)
    at1.run()
    assert not at1.exception
    assert t("ui.review.fortschritt", done=1, total=3) in [c.value for c in at1.caption]

    # Session 2: a fresh AppTest, same coder — progress comes back from the DB.
    at2 = _app(paths)
    at2.run()
    _start_coder(at2, "bob")
    assert not at2.exception
    assert t("ui.review.fortschritt", done=1, total=3) in [c.value for c in at2.caption]

    # The per-coder order is deterministic across sessions.
    assert _order_for(paths, "bob") == _order_for(paths, "bob")


# --------------------------------------------------------------------------- #
# M4 — relevance filter active: relevance question on every card
# --------------------------------------------------------------------------- #
def _relevanz_rows(paths, coder_name: str) -> list:
    """Valid ``_relevanz`` human codings for ``coder_name`` (via the DB)."""
    pv = _pv(paths)
    db = _open(paths)
    try:
        coder_id = db.get_or_create_coder(type="human", name=coder_name)
        return [
            r
            for r in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv)
            if r["variable"] == RELEVANZ_VARIABLE and int(r["valid"]) == 1
        ]
    finally:
        db.close()


def test_filter_active_relevance_question_shown_first(tmp_path):
    paths = _prepare_filter_project(tmp_path, min_n=3)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")
    assert not at.exception

    # The relevance question (heading + hint) opens the card.
    text = _all_text(at)
    assert t("ui.review.relevanz_frage") in text
    assert t("ui.review.relevanz_hinweis") in text
    # Both verdict buttons carry the j/n keyboard-shortcut prefixes.
    assert _button_prefixed(at, f"j{_SEP}") is not None
    assert _button_prefixed(at, f"n{_SEP}") is not None
    # No variable-category shortcut button until the segment is judged relevant.
    labels = [b.label for b in at.button]
    assert not any(str(lbl).startswith(f"0{_SEP}") for lbl in labels)


def test_filter_active_ja_reveals_variables_and_persists_relevanz(tmp_path):
    paths = _prepare_filter_project(tmp_path, min_n=3)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")

    # "Relevant" → the variable buttons (ordinal shortcut) appear; card stays.
    _button_prefixed(at, f"j{_SEP}").set_value(True)
    at.run()
    assert not at.exception
    assert _button_prefixed(at, f"0{_SEP}") is not None
    assert at.session_state["review_pos"] == 0  # not advanced yet

    # The verdict was persisted as a human coding value "1".
    rel = _relevanz_rows(paths, "anna")
    assert len(rel) == 1
    assert rel[0]["value"] == "1"


def test_filter_active_nein_skips_variables_advances_and_persists_zero(tmp_path):
    paths = _prepare_filter_project(tmp_path, min_n=3)
    order = _order_for(paths, "anna")

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")

    # "Not relevant" → card complete, advance, persist value "0".
    _button_prefixed(at, f"n{_SEP}").set_value(True)
    at.run()
    assert not at.exception
    assert at.session_state["review_pos"] == 1  # advanced past the first card

    rel = _relevanz_rows(paths, "anna")
    assert len(rel) == 1
    assert rel[0]["value"] == "0"
    assert int(rel[0]["segment_id"]) == order[0]

    # No codebook-variable codings were written for a "not relevant" card.
    pv = _pv(paths)
    db = _open(paths)
    try:
        coder_id = db.get_or_create_coder(type="human", name="anna")
        rows = [
            r
            for r in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv)
            if int(r["valid"]) == 1
        ]
    finally:
        db.close()
    assert all(r["variable"] == RELEVANZ_VARIABLE for r in rows)


def test_filter_active_completion_after_all_nein(tmp_path):
    paths = _prepare_filter_project(tmp_path, min_n=2)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")

    # Mark both cards "not relevant"; the sample is then fully judged.
    _button_prefixed(at, f"n{_SEP}").set_value(True)
    at.run()
    _button_prefixed(at, f"n{_SEP}").set_value(True)
    at.run()
    assert not at.exception

    assert t("ui.review.fertig", total=2) in [s.value for s in at.success]


def test_filter_inactive_has_no_relevance_question(tmp_path):
    # Regression: filter off → the M3 flow is unchanged (no relevance question).
    paths = _prepare_project(tmp_path, min_n=3)
    _draw_sample(paths)

    at = _app(paths)
    at.run()
    _start_coder(at, "anna")
    assert not at.exception

    text = _all_text(at)
    assert t("ui.review.relevanz_frage") not in text
    labels = [str(b.label) for b in at.button]
    assert not any(lbl.startswith(f"j{_SEP}") or lbl.startswith(f"n{_SEP}") for lbl in labels)
