"""Unit tests for the shared orchestration layer :mod:`kodiak.workflow`.

These exercise the workflow functions directly (no CLI, no argparse), on a
scratch project whose corpus is the shipped ``examples/`` fixtures with two
``mock`` coders. See docs/dev/M2_CONTRACT.md §3 (the module contract) and §7
(this test plan).
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from kodiak import stability, workflow
from kodiak.config import (
    RELEVANZ_VARIABLE,
    AuswertungConfig,
    Config,
    ImportConfig,
    KodiakError,
    KonfigurationsFehler,
    ModellConfig,
    ProjektConfig,
    PruefungConfig,
    RelevanzfilterConfig,
    SegmentierungConfig,
    codebuch_from_yaml,
    load_codebuch,
    read_codebuch_raw,
)
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.prompts import render_template_text

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Fixtures / builders
# --------------------------------------------------------------------------- #
def _config(
    *,
    with_import: bool = True,
    models=("mock-a", "mock-b"),
    prozent: float = 0.0,
    min_n: int = 0,
    dissens: bool = False,
    filter_aktiv: bool = False,
    filter_methode: str | None = None,
    filter_schlagwoerter=(),
    filter_modell: str | None = None,
    gef_prozent: float = 5.0,
    gef_min_n: int = 30,
    zeiteinheit: str | None = None,
) -> Config:
    """Build a validated Config directly (independent of the YAML writer).

    The ``prozent``/``min_n``/``dissens`` defaults reproduce the M2 default
    ``PruefungConfig``, so existing callers are unaffected. The M4 ``filter_*`` /
    ``gef_*`` / ``zeiteinheit`` keywords are all off by default, so pre-M4 callers
    are byte-identical.
    """
    modelle = [ModellConfig(name=n, provider="mock") for n in models]
    if filter_modell and filter_modell not in models:
        # A dedicated (inactive) mock filter model; filter use is independent of
        # the coding models (M4_CONTRACT §1.4).
        modelle.append(
            ModellConfig(name=filter_modell, provider="mock", aktiv=False)
        )
    kwargs: dict = {
        "projekt": ProjektConfig(name="wf-test"),
        "modelle": modelle,
        "segmentierung": SegmentierungConfig(strategie="ganzer_text"),
        "relevanzfilter": RelevanzfilterConfig(
            aktiv=filter_aktiv,
            methode=filter_methode,
            schlagwoerter=list(filter_schlagwoerter),
            modell=filter_modell,
        ),
        "pruefung": PruefungConfig(
            stichprobe_prozent=prozent,
            stichprobe_min_n=min_n,
            dissens_faelle_einschliessen=dissens,
            gefiltert_prozent=gef_prozent,
            gefiltert_min_n=gef_min_n,
        ),
        "auswertung": AuswertungConfig(
            zeiteinheit=zeiteinheit if zeiteinheit is not None else "keine"
        ),
    }
    if with_import:
        kwargs["import_"] = ImportConfig(
            importer="generic_csv",
            params={
                "datei": str((EXAMPLES / "beispiel_daten.csv").resolve()),
                "spalten": {
                    "id": "id",
                    "text": "text",
                    "datum": "datum",
                    "meta": ["quelle"],
                },
            },
        )
    return Config(**kwargs)


def _codebuch():
    return load_codebuch(EXAMPLES / "beispiel_codebuch.yaml")


def _codebuch_raw() -> str:
    return read_codebuch_raw(EXAMPLES / "beispiel_codebuch.yaml")


def _open_db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "projekt.db")
    db.init_schema()
    return db


def _coded_project(tmp_path: Path, config: Config):
    """Import → segment → code (mock) the example corpus; return (db, codebuch, raw)."""
    db = _open_db(tmp_path)
    codebuch = _codebuch()
    raw = _codebuch_raw()
    workflow.run_import(db, config, project_dir=tmp_path)
    workflow.run_segment(db, config)
    workflow.run_code(db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True)
    return db, codebuch, raw


def _fill_and_import_humans(db, config, codebuch, raw, ergebnisse: Path, names):
    """Fill the drawn Prüfliste with allowed values and import it as human coders."""
    frame = pd.read_csv(
        ergebnisse / "pruefliste.csv", dtype=str, keep_default_na=False
    )
    frame["haltung"] = "1"
    frame["fokus"] = "produktivitaet"
    filled = ergebnisse / "filled.csv"
    frame.to_csv(filled, index=False, encoding="utf-8")
    for name in names:
        workflow.import_review_csv(
            db,
            config,
            codebuch,
            path=filled,
            codierer=name,
            ersetzen=False,
            codebuch_raw=raw,
        )


# --------------------------------------------------------------------------- #
# run_import — counts + dedup on a second call
# --------------------------------------------------------------------------- #
def test_run_import_counts_and_dedup(tmp_path):
    db = _open_db(tmp_path)
    config = _config()
    try:
        first = workflow.run_import(db, config, project_dir=tmp_path)
        assert first.n_new == 20
        assert first.n_skipped == 0
        assert db.count_documents() == 20

        # Re-import the same corpus: every row is a duplicate (dedup on source_id).
        second = workflow.run_import(db, config, project_dir=tmp_path)
        assert second.n_new == 0
        assert second.n_skipped == 20
        assert db.count_documents() == 20
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# run_segment
# --------------------------------------------------------------------------- #
def test_run_segment(tmp_path):
    db = _open_db(tmp_path)
    config = _config()
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        seg = workflow.run_segment(db, config)
        assert seg.n_documents == 20
        assert seg.n_segments == 20  # ganzer_text -> one segment per document
        assert seg.long_segments == []  # short example texts
        assert db.count_segments() == 20

        # Idempotent: a second segmentation pass adds nothing (all already done).
        again = workflow.run_segment(db, config)
        assert again.n_documents == 0
        assert again.n_segments == 0
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# run_code — writes codings, creates a prompt version, resumes to 0
# --------------------------------------------------------------------------- #
def test_run_code_writes_and_resumes(tmp_path):
    db = _open_db(tmp_path)
    config = _config()
    codebuch = _codebuch()
    raw = _codebuch_raw()
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        workflow.run_segment(db, config)

        first = workflow.run_code(
            db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True
        )
        assert not first.paused
        assert first.prompt_version_id > 0
        # A prompt version was created for the active codebook.
        assert db.latest_prompt_version_id() == first.prompt_version_id
        # 20 segments x 2 coders x 2 variables = 80 codings.
        assert sum(1 for _ in db.iter_codings()) == 80
        total_ok = sum(s["n_ok"] for s in first.stats.values())
        assert total_ok == 80

        # Resume: the second call finds nothing left to code.
        second = workflow.run_code(
            db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True
        )
        assert second.prompt_version_id == first.prompt_version_id
        assert sum(s["n_ok"] for s in second.stats.values()) == 0
        assert sum(1 for _ in db.iter_codings()) == 80  # no duplicates
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# run_analyze — non-empty reports, files written, no fallback, no-human warning
# --------------------------------------------------------------------------- #
def test_run_analyze_reports_and_files(tmp_path):
    db = _open_db(tmp_path)
    config = _config()
    codebuch = _codebuch()
    raw = _codebuch_raw()
    ergebnisse = tmp_path / "ergebnisse"
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        workflow.run_segment(db, config)
        workflow.run_code(
            db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True
        )

        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=ergebnisse,
            html_reports=False,
        )

        # Reportable-LLM + diagnostic blocks; no humans -> no human block.
        assert len(result.reports) == 2
        titles = [title for title, _ in result.reports]
        assert titles[0] == t(
            "cli.analyze.title_reportable_llm",
            llm_label=t("cli.analyze.title_full_corpus"),
        )
        assert titles[1] == t("cli.analyze.title_diagnostic")
        for _title, report in result.reports:
            assert report.per_variable  # every variable produced a result

        # Active codebook was coded -> no fallback. With zero human coders the
        # no-human-codings warning is emitted (methode.md / plan §15 #10).
        assert result.used_fallback_version is False
        assert t("cli.analyze.warn_no_human_codings") in result.warnings

        # Files written: both datasets + the JSON summary are listed and exist.
        assert (ergebnisse / "datensatz.csv").exists()
        assert (ergebnisse / "datensatz_wide.csv").exists()
        assert (ergebnisse / "reliabilitaet.json").exists()
        assert (ergebnisse / "reliabilitaet.json") in result.export_paths
        assert result.prompt_version_id == db.latest_prompt_version_id()
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# run_analyze — human codings but no random sample -> reportable block skipped
#               with a localized warning (no LLM-only alpha mislabelled human)
# --------------------------------------------------------------------------- #
def test_run_analyze_human_without_random_sample_warns(tmp_path):
    db = _open_db(tmp_path)
    config = _config()
    codebuch = _codebuch()
    raw = _codebuch_raw()
    ergebnisse = tmp_path / "ergebnisse"
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        workflow.run_segment(db, config)
        coded = workflow.run_code(
            db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True
        )
        pv_id = coded.prompt_version_id

        # A human coding under the analyzed pv, but no pruefliste.csv exists, so
        # there is no random-sample (zufall) stratum.
        human = db.get_or_create_coder(type="human", name="anna")
        run = db.create_run(coder_id=human, prompt_version_id=pv_id)
        seg_id = int(next(db.iter_segments())["id"])
        db.insert_coding(
            segment_id=seg_id,
            coder_id=human,
            run_id=run,
            prompt_version_id=pv_id,
            variable="haltung",
            value="1",  # allowed ordinal value in the example codebook
            quotes=[],
            rationale=None,
            raw_response="",
            valid=True,
            error=None,
            repeat_index=0,
        )
        db.finish_run(run, status="ok", stats={})

        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=ergebnisse,
            html_reports=False,
        )

        assert t("cli.analyze.warn_no_random_sample") in result.warnings
        # F23: with a human coding present the no-human-codings warning is NOT
        # emitted (only the no-random-sample one is).
        assert t("cli.analyze.warn_no_human_codings") not in result.warnings
        # No reportable human-vs-LLM block was produced (only the two LLM blocks).
        assert len(result.reports) == 2
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Guard errors
# --------------------------------------------------------------------------- #
def test_run_import_without_importer_raises(tmp_path):
    db = _open_db(tmp_path)
    config = _config(with_import=False)  # import_ defaults to None
    try:
        assert config.import_ is None
        with pytest.raises(KonfigurationsFehler) as excinfo:
            workflow.run_import(db, config, project_dir=tmp_path)
        assert str(excinfo.value) == t("error.config.importer_missing")
    finally:
        db.close()


def test_run_code_without_active_models_raises(tmp_path):
    db = _open_db(tmp_path)
    config = _config(models=())  # no models -> no active models
    codebuch = _codebuch()
    raw = _codebuch_raw()
    try:
        assert config.aktive_modelle() == []
        with pytest.raises(KonfigurationsFehler) as excinfo:
            workflow.run_code(
                db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True
            )
        assert str(excinfo.value) == t("error.config.no_active_models")
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M3 — review sampling (draw_review_sample / load_review_sample)
# --------------------------------------------------------------------------- #
def test_draw_review_sample_min_n_dominates_and_format(tmp_path):
    # 20 segments; pct=5 -> k_pct=1, min_n=10 -> k=10 (min_n dominates).
    config = _config(prozent=5.0, min_n=10)
    db, codebuch, _raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        result = workflow.draw_review_sample(
            db, config, codebuch, ergebnisse=erg
        )
        assert result.n_zufall == 10
        # small-cells warning (10 // 3 == 3 < 20) for each variable.
        assert (
            t(
                "workflow.review.warn_small_cells",
                variable="fokus",
                n=10,
                erwartet=3,
                kategorien=3,
            )
            in result.warnings
        )
        # no human coders registered -> few-humans warning.
        assert t("workflow.review.warn_few_humans") in result.warnings
        # pruefliste.csv column layout: M4 adds ``_relevanz`` before ``codierer``.
        frame = pd.read_csv(result.path, dtype=str, keep_default_na=False)
        assert list(frame.columns) == [
            "segment_id",
            "document_id",
            "source_id",
            "datum",
            "text",
            "stratum",
            "haltung",
            "fokus",
            "_relevanz",
            "codierer",
        ]
        # determinism: a second draw yields the same items.
        again = workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        assert [(i.segment_id, i.stratum) for i in result.items] == [
            (i.segment_id, i.stratum) for i in again.items
        ]
    finally:
        db.close()


def test_draw_review_sample_min_n_capped_at_n(tmp_path):
    # min_n exceeds N -> the whole corpus is drawn, with a capped warning.
    config = _config(prozent=0.0, min_n=100)
    db, codebuch, _raw = _coded_project(tmp_path, config)
    try:
        result = workflow.draw_review_sample(
            db, config, codebuch, ergebnisse=tmp_path / "ergebnisse"
        )
        assert result.n_zufall == 20  # capped at N
        assert (
            t("workflow.review.warn_min_n_capped", min_n=100, n=20)
            in result.warnings
        )
    finally:
        db.close()


def test_draw_review_sample_empty_raises(tmp_path):
    # No percentage, no min_n, no dissent rows -> nothing to review -> error.
    config = _config(prozent=0.0, min_n=0, dissens=False)
    db, codebuch, _raw = _coded_project(tmp_path, config)
    try:
        with pytest.raises(KodiakError) as excinfo:
            workflow.draw_review_sample(
                db, config, codebuch, ergebnisse=tmp_path / "ergebnisse"
            )
        assert str(excinfo.value) == t("error.workflow.stichprobe_leer")
    finally:
        db.close()


def test_load_review_sample_roundtrip_and_errors(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, _raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        # missing file -> localized KodiakError.
        with pytest.raises(KodiakError) as excinfo:
            workflow.load_review_sample(erg)
        assert str(excinfo.value) == t(
            "error.workflow.keine_pruefliste", path=erg / "pruefliste.csv"
        )

        drawn = workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        loaded = workflow.load_review_sample(erg)
        assert [(i.segment_id, i.stratum) for i in loaded] == [
            (i.segment_id, i.stratum) for i in drawn.items
        ]

        # An unknown stratum value aborts (M1 amendment 9 preserved).
        frame = pd.read_csv(erg / "pruefliste.csv", dtype=str, keep_default_na=False)
        frame.loc[0, "stratum"] = "sonstiges"
        frame.to_csv(erg / "pruefliste.csv", index=False, encoding="utf-8")
        with pytest.raises(KodiakError):
            workflow.load_review_sample(erg)
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M3 — blind-coding support
# --------------------------------------------------------------------------- #
def test_start_review_order_and_done(tmp_path):
    config = _config(prozent=50.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        pv = workflow.ensure_prompt_version(db, raw)
        workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        items = workflow.load_review_sample(erg)

        anna = workflow.start_review(
            db, codebuch, coder_name="anna", items=items, prompt_version_id=pv
        )
        anna_again = workflow.start_review(
            db, codebuch, coder_name="anna", items=items, prompt_version_id=pv
        )
        # Deterministic per coder name; a permutation of the sample.
        assert anna.order == anna_again.order
        assert sorted(anna.order) == sorted(i.segment_id for i in items)
        assert anna.total == len(items)
        # A different coder sees a different order.
        bea = workflow.start_review(
            db, codebuch, coder_name="bea", items=items, prompt_version_id=pv
        )
        assert anna.order != bea.order
        assert anna.done == set()  # nothing coded yet

        seg = anna.order[0]
        run_id = workflow.review_run_id(
            db, coder_id=anna.coder_id, prompt_version_id=pv
        )
        # Only one variable coded -> segment NOT yet done.
        workflow.save_human_value(
            db,
            codebuch,
            coder_id=anna.coder_id,
            run_id=run_id,
            prompt_version_id=pv,
            segment_id=seg,
            variable="haltung",
            value="1",
        )
        partial = workflow.start_review(
            db, codebuch, coder_name="anna", items=items, prompt_version_id=pv
        )
        assert seg not in partial.done
        # Second variable coded -> now done across all variables.
        workflow.save_human_value(
            db,
            codebuch,
            coder_id=anna.coder_id,
            run_id=run_id,
            prompt_version_id=pv,
            segment_id=seg,
            variable="fokus",
            value="produktivitaet",
        )
        complete = workflow.start_review(
            db, codebuch, coder_name="anna", items=items, prompt_version_id=pv
        )
        assert seg in complete.done
    finally:
        db.close()


def test_save_human_value_insert_replace_invalid(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        pv = workflow.ensure_prompt_version(db, raw)
        coder_id = db.get_or_create_coder(type="human", name="anna")
        run_id = workflow.review_run_id(db, coder_id=coder_id, prompt_version_id=pv)
        seg_id = int(next(db.iter_segments())["id"])

        def _haltung_rows():
            return [
                c
                for c in db.codings_by_coder(
                    coder_id=coder_id, prompt_version_id=pv
                )
                if c["variable"] == "haltung"
            ]

        workflow.save_human_value(
            db, codebuch, coder_id=coder_id, run_id=run_id,
            prompt_version_id=pv, segment_id=seg_id, variable="haltung", value="1",
        )
        rows = _haltung_rows()
        assert len(rows) == 1 and rows[0]["value"] == "1" and int(rows[0]["valid"]) == 1

        # Re-click a different category replaces the previous value (one row).
        workflow.save_human_value(
            db, codebuch, coder_id=coder_id, run_id=run_id,
            prompt_version_id=pv, segment_id=seg_id, variable="haltung", value="2",
        )
        rows = _haltung_rows()
        assert len(rows) == 1 and rows[0]["value"] == "2"

        # An illegal value raises a localized error.
        with pytest.raises(KodiakError) as excinfo:
            workflow.save_human_value(
                db, codebuch, coder_id=coder_id, run_id=run_id,
                prompt_version_id=pv, segment_id=seg_id, variable="haltung", value="9",
            )
        assert str(excinfo.value) == t(
            "error.workflow.wert_unzulaessig", wert="9", variable="haltung"
        )
    finally:
        db.close()


def test_review_run_id_singleton_never_running(tmp_path):
    config = _config(prozent=30.0)
    db, _codebuch, raw = _coded_project(tmp_path, config)
    try:
        pv = workflow.ensure_prompt_version(db, raw)
        coder_id = db.get_or_create_coder(type="human", name="anna")
        first = workflow.review_run_id(db, coder_id=coder_id, prompt_version_id=pv)
        second = workflow.review_run_id(db, coder_id=coder_id, prompt_version_id=pv)
        assert first == second  # singleton per (coder, pv)
        running = db._conn.execute(
            "SELECT COUNT(*) AS n FROM runs WHERE status = 'running'"
        ).fetchone()["n"]
        assert running == 0  # never left running
    finally:
        db.close()


def test_save_segment_comment_and_notizen(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        pv = workflow.ensure_prompt_version(db, raw)
        coder_id = db.get_or_create_coder(type="human", name="anna")
        run_id = workflow.review_run_id(db, coder_id=coder_id, prompt_version_id=pv)
        seg_id = int(next(db.iter_segments())["id"])
        for var, val in (("haltung", "1"), ("fokus", "produktivitaet")):
            workflow.save_human_value(
                db, codebuch, coder_id=coder_id, run_id=run_id,
                prompt_version_id=pv, segment_id=seg_id, variable=var, value=val,
            )
        # The comment lands on all of this coder's codings for the segment.
        n = workflow.save_segment_comment(
            db, coder_id=coder_id, prompt_version_id=pv,
            segment_id=seg_id, comment="tricky case",
        )
        assert n == 2
        rows = [
            c
            for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv)
            if int(c["segment_id"]) == seg_id
        ]
        assert all(c["rationale"] == "tricky case" for c in rows)

        # notizen round-trip (db-level, as the review UI uses it).
        nid = db.add_notiz(
            segment_id=seg_id, coder_id=coder_id, typ="unsicher", text=""
        )
        assert [r["id"] for r in db.list_notizen(segment_id=seg_id)] == [nid]
        assert db.delete_notiz(nid) is True
        assert db.list_notizen(segment_id=seg_id) == []
    finally:
        db.close()


def test_save_segment_comment_returns_zero_without_coding(tmp_path):
    """F08/F31: a comment has no row to land on until a category is coded, so
    ``save_segment_comment`` updates nothing (returns 0) — the caller must not
    claim success. Regression for the silent comment-loss path."""
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        pv = workflow.ensure_prompt_version(db, raw)
        coder_id = db.get_or_create_coder(type="human", name="anna")
        seg_id = int(next(db.iter_segments())["id"])
        # No human coding written for this coder/segment yet.
        n = workflow.save_segment_comment(
            db, coder_id=coder_id, prompt_version_id=pv,
            segment_id=seg_id, comment="note before coding",
        )
        assert n == 0
        # And nothing was persisted onto any of this coder's rows for the segment.
        rows = [
            c
            for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv)
            if int(c["segment_id"]) == seg_id
        ]
        assert rows == []
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M3 — pilot mode
# --------------------------------------------------------------------------- #
def test_draw_pilot_sample_persist_and_reuse(tmp_path):
    config = _config()
    db = _open_db(tmp_path)
    erg = tmp_path / "ergebnisse"
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        workflow.run_segment(db, config)
        ids = workflow.draw_pilot_sample(db, n=5, ergebnisse=erg)
        assert len(ids) == 5
        assert (erg / "pilotstichprobe.csv").exists()
        # Reuse: a larger n returns the SAME persisted sample (resume).
        again = workflow.draw_pilot_sample(db, n=10, ergebnisse=erg)
        assert again == ids
    finally:
        db.close()


def test_run_pilot_mock_with_order_test(tmp_path):
    config = _config(models=("mock-a", "mock-b"))
    db = _open_db(tmp_path)
    codebuch = _codebuch()
    raw = _codebuch_raw()
    erg = tmp_path / "ergebnisse"
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        workflow.run_segment(db, config)
        result = workflow.run_pilot(
            db, config, codebuch, codebuch_raw=raw, env={},
            ergebnisse=erg, n=10, reihenfolge_test=True, force_mock=True,
        )
        assert not result.paused
        assert len(result.sample_ids) == 10
        assert set(result.stats) == {"mock-a", "mock-b"}
        assert all(s["n_ok"] > 0 for s in result.stats.values())

        # Diagnostic LLM-only report over the sample.
        assert result.report.scope == "diagnostic"
        assert result.report.coder_group == "llm"

        # Pairwise model × model confusion (two mock models disagree).
        assert result.confusion
        assert result.dissens  # dissent detection found disagreements

        # Order test: its own prompt version, distinct hash, own codings.
        assert result.order_test is not None
        assert result.order_test_uebersprungen is None
        for row in result.order_test:
            assert row.kategorien == codebuch.variable(row.variable).erlaubte_werte_str()
            assert 0.0 <= row.max_verschiebung <= 1.0
        hashes = {
            r["hash"]
            for r in db._conn.execute("SELECT hash FROM prompt_versions").fetchall()
        }
        assert len(hashes) == 2
        pv2 = next(
            int(r["id"])
            for r in db._conn.execute("SELECT id FROM prompt_versions").fetchall()
            if int(r["id"]) != result.prompt_version_id
        )
        assert db.count_codings(prompt_version_id=pv2) > 0

        # analyze resolves the ACTIVE codebook pv, never the permuted pv2.
        analyzed = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=False,
        )
        assert analyzed.prompt_version_id == result.prompt_version_id
        assert analyzed.prompt_version_id != pv2
    finally:
        db.close()


def test_draw_review_sample_dissens_scoped_to_active_pv(tmp_path):
    """F27: after a reihenfolge-test pilot, the dissens stratum is scoped to the
    ACTIVE codebook pv (the main coding), not the permuted pilot version.
    """
    config = _config(models=("mock-a", "mock-b"), prozent=25.0, dissens=True)
    db = _open_db(tmp_path)
    codebuch = _codebuch()
    raw = _codebuch_raw()
    erg = tmp_path / "ergebnisse"
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        workflow.run_segment(db, config)
        pilot = workflow.run_pilot(
            db, config, codebuch, codebuch_raw=raw, env={},
            ergebnisse=erg, n=10, reihenfolge_test=True, force_mock=True,
        )
        active_pv = pilot.prompt_version_id
        permuted_pv = next(
            int(r["id"])
            for r in db._conn.execute("SELECT id FROM prompt_versions").fetchall()
            if int(r["id"]) != active_pv
        )
        # Fill the whole corpus under the active pv.
        workflow.run_code(db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True)

        result = workflow.draw_review_sample(
            db, config, codebuch, ergebnisse=erg, codebuch_raw=raw
        )
        sampled = {it.segment_id for it in result.items if it.stratum == "zufall"}
        dissens_drawn = {it.segment_id for it in result.items if it.stratum == "dissens"}

        expected = workflow._dissent_segments(db, active_pv) - sampled
        permuted = workflow._dissent_segments(db, permuted_pv) - sampled
        assert dissens_drawn == expected
        assert dissens_drawn != permuted  # genuinely different scoping
    finally:
        db.close()


_ORDINAL_ONLY_CODEBUCH = """\
kontext: probe
variablen:
  - name: haltung
    typ: ordinal
    kategorien:
      - {wert: 0, label: neg}
      - {wert: 1, label: mid}
      - {wert: 2, label: pos}
"""


def test_run_pilot_order_skipped_without_nominal(tmp_path):
    config = _config()
    db = _open_db(tmp_path)
    codebuch = codebuch_from_yaml(_ORDINAL_ONLY_CODEBUCH)
    erg = tmp_path / "ergebnisse"
    try:
        workflow.run_import(db, config, project_dir=tmp_path)
        workflow.run_segment(db, config)
        result = workflow.run_pilot(
            db, config, codebuch, codebuch_raw=_ORDINAL_ONLY_CODEBUCH, env={},
            ergebnisse=erg, n=5, reihenfolge_test=True, force_mock=True,
        )
        assert result.order_test is None
        assert result.order_test_uebersprungen == t("workflow.pilot.order_skipped")
        # No second prompt version was created (nothing permuted).
        n_pv = db._conn.execute(
            "SELECT COUNT(*) AS n FROM prompt_versions"
        ).fetchone()["n"]
        assert n_pv == 1
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M3 — run_analyze extension (confusion + few-humans + HTML reports)
# --------------------------------------------------------------------------- #
def test_run_analyze_confusion_single_human_no_html(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        _fill_and_import_humans(db, config, codebuch, raw, erg, ["anna"])
        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=False,
        )
        # Human codings on the random sample -> confusion present.
        assert result.confusion
        # Exactly one human coder -> the few-humans caveat.
        assert t("workflow.analyze.warn_few_humans") in result.warnings
        # html_reports=False writes no HTML.
        assert result.report_html is None
        assert result.document_reports == []
        assert not (erg / "reliabilitaet.html").exists()
    finally:
        db.close()


def test_run_analyze_reports_wiring_kwargs(tmp_path, monkeypatch):
    """run_analyze wires the M4 reports interfaces with the right kwargs.

    Monkeypatches the three reports entry points to stubs so the suite is green
    independently of Agent G's parallel progress; asserts the passed kwargs
    (``fn_schaetzung`` into the reliability report; ``sample_info`` /
    ``fn_schaetzung`` / ``zeitreihe_pfad`` / ``analyze_summary`` into the methods
    report) and that the result carries the returned paths.
    """
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    captured: dict = {}

    def fake_rel(**kwargs):
        captured["rel"] = kwargs
        out = Path(kwargs["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("stub", encoding="utf-8")
        return out

    def fake_docs(*_args, **_kwargs):
        return [erg / "reports" / "d.html"]

    def fake_methods(_db, _config, _codebuch, **kwargs):
        captured["methods"] = kwargs
        out = Path(kwargs["out_dir"]) / "methodenbericht.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("stub", encoding="utf-8")
        return out

    monkeypatch.setattr("kodiak.reports.render_reliability_report", fake_rel)
    monkeypatch.setattr("kodiak.reports.render_all_document_reports", fake_docs)
    monkeypatch.setattr("kodiak.reports.render_methods_report", fake_methods)

    try:
        workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        _fill_and_import_humans(db, config, codebuch, raw, erg, ["anna", "bea"])
        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=True,
        )
        assert result.confusion
        # Two human coders -> the few-humans caveat is not emitted.
        assert t("workflow.analyze.warn_few_humans") not in result.warnings

        # Reliability report received the (additive) fn_schaetzung kwarg (None
        # here: the filter is inactive).
        assert "fn_schaetzung" in captured["rel"]
        assert captured["rel"]["fn_schaetzung"] is None

        # Methods report received the wired kwargs.
        m = captured["methods"]
        assert m["fn_schaetzung"] is None
        assert m["zeitreihe_pfad"] is None  # zeiteinheit 'keine'
        assert m["analyze_summary"]["prompt_version_id"] == result.prompt_version_id
        # A Prüfliste was drawn -> sample_info is a dict (not None).
        assert m["sample_info"]["n_dissens"] == 0
        assert m["sample_info"]["n_gefiltert"] == 0
        assert m["sample_info"]["n_zufall"] > 0

        # The returned paths land on the result object.
        assert result.report_html is not None and result.report_html.exists()
        assert result.document_reports
        assert result.methodenbericht_pfad is not None
        assert result.methodenbericht_pfad.exists()
    finally:
        db.close()


def test_save_human_value_correction_keeps_comment(tmp_path):
    """A correction re-click must not erase a previously saved segment comment."""
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        pv = workflow.ensure_prompt_version(db, raw)
        coder_id = db.get_or_create_coder(type="human", name="anna")
        run_id = workflow.review_run_id(db, coder_id=coder_id, prompt_version_id=pv)
        seg_id = int(next(db.iter_segments())["id"])

        # Code both variables, then attach a segment comment (lands on ALL rows).
        for var, val in (("haltung", "1"), ("fokus", "produktivitaet")):
            workflow.save_human_value(
                db, codebuch, coder_id=coder_id, run_id=run_id,
                prompt_version_id=pv, segment_id=seg_id, variable=var, value=val,
            )
        workflow.save_segment_comment(
            db, coder_id=coder_id, prompt_version_id=pv,
            segment_id=seg_id, comment="tricky case",
        )

        # Correct one variable: the replacement row must carry the comment over.
        workflow.save_human_value(
            db, codebuch, coder_id=coder_id, run_id=run_id,
            prompt_version_id=pv, segment_id=seg_id, variable="haltung", value="2",
        )
        rows = {
            c["variable"]: c
            for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=pv)
            if int(c["segment_id"]) == seg_id
        }
        assert rows["haltung"]["value"] == "2"  # the correction landed
        assert rows["haltung"]["rationale"] == "tricky case"  # comment preserved
        assert rows["fokus"]["rationale"] == "tricky case"  # untouched row intact
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M4 — relevance-filter helpers
# --------------------------------------------------------------------------- #
def _imported_segmented(tmp_path: Path, config: Config):
    """Import + segment the example corpus (no coding); return (db, codebuch, raw)."""
    db = _open_db(tmp_path)
    codebuch = _codebuch()
    raw = _codebuch_raw()
    workflow.run_import(db, config, project_dir=tmp_path)
    workflow.run_segment(db, config)
    return db, codebuch, raw


def _set_relevance(db: Database, *, n_relevant: int) -> list[int]:
    """Mark the first ``n_relevant`` segments relevant, the rest discarded.

    Every segment ends up decided (``offen == 0``); returns the sorted ids.
    """
    seg_ids = sorted(int(s["id"]) for s in db.iter_segments())
    for i, sid in enumerate(seg_ids):
        db.set_relevance(segment_id=sid, relevant=i < n_relevant, source="schlagwort")
    return seg_ids


def _insert_relevanz(db, *, pv: int, coder_name: str, segment_id: int, value: str):
    """Insert one human ``_relevanz`` coding directly (mirrors the blind-UI path)."""
    cid = db.get_or_create_coder(type="human", name=coder_name)
    run = db.create_run(coder_id=cid, prompt_version_id=pv)
    db.insert_coding(
        segment_id=segment_id,
        coder_id=cid,
        run_id=run,
        prompt_version_id=pv,
        variable=RELEVANZ_VARIABLE,
        value=value,
        quotes=[],
        rationale=None,
        raw_response="",
        valid=True,
        error=None,
        repeat_index=0,
    )
    db.finish_run(run, status="ok", stats={})
    return cid


def _import_csv(
    db, config, codebuch, raw, tmp: Path, *, rows, columns, codierer=None, ersetzen=False
):
    """Write a check-list CSV and import it; return ``(written, skipped)``."""
    p = tmp / "imp.csv"
    pd.DataFrame(rows, columns=columns).to_csv(p, index=False, encoding="utf-8")
    return workflow.import_review_csv(
        db,
        config,
        codebuch,
        path=p,
        codierer=codierer,
        ersetzen=ersetzen,
        codebuch_raw=raw,
    )


# --------------------------------------------------------------------------- #
# M4 — Wilson CI + false-negative estimate math
# --------------------------------------------------------------------------- #
def test_wilson_ci_reference():
    # Standard Wilson score interval (z = 1.959964) for k=3, n=10.
    lo, hi = workflow._wilson_ci(3, 10)
    assert lo == pytest.approx(0.108, abs=1e-3)
    assert hi == pytest.approx(0.603, abs=1e-3)
    # n == 0 -> degenerate (0, 0); bounds stay within [0, 1].
    assert workflow._wilson_ci(0, 0) == (0.0, 0.0)
    lo0, hi0 = workflow._wilson_ci(0, 30)
    assert lo0 == 0.0 and 0.0 < hi0 < 1.0


def test_false_negative_estimate_majority_tie_and_wilson(tmp_path):
    config = _config()
    db, _codebuch, _raw = _coded_project(tmp_path, config)
    try:
        pv = db.latest_prompt_version_id()
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        a, b, c, d = seg[0], seg[1], seg[2], seg[3]
        # Human relevance judgments on the gefiltert stratum {a, b, c}:
        #   a: 1,1,0 -> majority relevant
        #   b: 1,0   -> tie -> relevant (conservative)
        #   c: 0,0,0 -> not relevant
        _insert_relevanz(db, pv=pv, coder_name="anna", segment_id=a, value="1")
        _insert_relevanz(db, pv=pv, coder_name="bea", segment_id=a, value="1")
        _insert_relevanz(db, pv=pv, coder_name="cara", segment_id=a, value="0")
        _insert_relevanz(db, pv=pv, coder_name="anna", segment_id=b, value="1")
        _insert_relevanz(db, pv=pv, coder_name="bea", segment_id=b, value="0")
        _insert_relevanz(db, pv=pv, coder_name="anna", segment_id=c, value="0")
        _insert_relevanz(db, pv=pv, coder_name="bea", segment_id=c, value="0")
        _insert_relevanz(db, pv=pv, coder_name="cara", segment_id=c, value="0")
        # A judgment OUTSIDE the stratum must be ignored.
        _insert_relevanz(db, pv=pv, coder_name="anna", segment_id=d, value="1")
        # An LLM _relevanz coding must be ignored (only human votes count).
        llm_id = int(db.list_coders(type="llm")[0]["id"])
        run = db.create_run(coder_id=llm_id, prompt_version_id=pv)
        db.insert_coding(
            segment_id=c, coder_id=llm_id, run_id=run, prompt_version_id=pv,
            variable=RELEVANZ_VARIABLE, value="1", quotes=[], rationale=None,
            raw_response="", valid=True, error=None, repeat_index=0,
        )
        db.finish_run(run, status="ok", stats={})

        est = workflow._false_negative_estimate(
            db, prompt_version_id=pv, gefiltert_ids={a, b, c}, n_verworfen=50
        )
        assert est["n_bewertet"] == 3
        assert est["n_relevant_laut_mensch"] == 2  # a + b(tie), not c
        assert est["fn_quote"] == pytest.approx(2 / 3)
        assert est["n_codierer"] == 3  # anna, bea, cara
        assert est["n_stichprobe"] == 3
        assert est["n_verworfen"] == 50
        lo, hi = workflow._wilson_ci(2, 3)
        assert est["ci_low"] == pytest.approx(lo)
        assert est["ci_high"] == pytest.approx(hi)

        # No human judgments on the stratum -> None.
        assert (
            workflow._false_negative_estimate(
                db, prompt_version_id=pv, gefiltert_ids=set(), n_verworfen=0
            )
            is None
        )
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M4 — gefiltert stratum sizing + zufall-from-relevant + guard
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "n_rel,n_irrel,gp,gmn,expected",
    [
        (6, 14, 50.0, 3, 7),   # percentage dominates: round(7.0) = 7
        (6, 14, 5.0, 10, 10),  # minimum dominates: max(round(0.7)=1, 10) = 10
        (12, 8, 50.0, 30, 8),  # population cap: min(8, max(4, 30)=30) = 8
    ],
)
def test_gefiltert_stratum_size_formula(tmp_path, n_rel, n_irrel, gp, gmn, expected):
    config = _config(
        filter_aktiv=True, prozent=0.0, min_n=0, gef_prozent=gp, gef_min_n=gmn
    )
    db, codebuch, _raw = _imported_segmented(tmp_path, config)
    try:
        _set_relevance(db, n_relevant=n_rel)
        result = workflow.draw_review_sample(
            db, config, codebuch, ergebnisse=tmp_path / "ergebnisse"
        )
        assert result.n_gefiltert == expected
    finally:
        db.close()


def test_draw_review_sample_zufall_relevant_only_and_guard(tmp_path):
    config = _config(filter_aktiv=True, prozent=100.0, min_n=0)
    db, codebuch, _raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        # Guard: every segment still undecided (offen == 20) -> filter_ausstehend.
        with pytest.raises(KodiakError) as excinfo:
            workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        assert str(excinfo.value) == t("error.coding.filter_ausstehend", n=20)

        seg_ids = _set_relevance(db, n_relevant=8)
        relevant_ids = set(seg_ids[:8])
        irrelevant_ids = set(seg_ids[8:])
        result = workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        zufall = {i.segment_id for i in result.items if i.stratum == "zufall"}
        gefiltert = {i.segment_id for i in result.items if i.stratum == "gefiltert"}
        # prozent=100 -> the whole relevant population is the random sample.
        assert zufall == relevant_ids
        assert gefiltert <= irrelevant_ids
        assert zufall.isdisjoint(gefiltert)
        assert result.n_zufall == 8
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M4 — _read_strata 3-tuple + gefiltert acceptance + pruefliste _relevanz column
# --------------------------------------------------------------------------- #
def test_read_strata_three_tuple_and_unknown_rejected(tmp_path):
    config = _config(filter_aktiv=True, prozent=50.0)
    db, codebuch, _raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        _set_relevance(db, n_relevant=10)
        workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)

        zufall, dissens, gefiltert = workflow._read_strata(erg)
        assert zufall and gefiltert  # both populated; gefiltert accepted
        assert dissens == set()
        assert zufall.isdisjoint(gefiltert)

        # An unknown stratum value still aborts (M1 amendment 9 preserved).
        frame = pd.read_csv(erg / "pruefliste.csv", dtype=str, keep_default_na=False)
        frame.loc[0, "stratum"] = "sonstiges"
        frame.to_csv(erg / "pruefliste.csv", index=False, encoding="utf-8")
        with pytest.raises(KodiakError):
            workflow._read_strata(erg)
    finally:
        db.close()


def test_pruefliste_relevanz_column_position_filter_active(tmp_path):
    config = _config(filter_aktiv=True, prozent=50.0)
    db, codebuch, _raw = _imported_segmented(tmp_path, config)
    try:
        _set_relevance(db, n_relevant=10)
        result = workflow.draw_review_sample(
            db, config, codebuch, ergebnisse=tmp_path / "ergebnisse"
        )
        frame = pd.read_csv(result.path, dtype=str, keep_default_na=False)
        var_names = codebuch.variablen_namen()
        assert list(frame.columns) == (
            ["segment_id", "document_id", "source_id", "datum", "text", "stratum"]
            + var_names
            + ["_relevanz", "codierer"]
        )
        # _relevanz is always written empty (humans fill it during blind coding).
        assert (frame["_relevanz"] == "").all()
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M4 — import_review_csv _relevanz rules
# --------------------------------------------------------------------------- #
_IMP_COLS = ["segment_id", "stratum", "haltung", "fokus", "_relevanz", "codierer"]


def test_import_relevanz_happy_path(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        rows = [
            {"segment_id": seg[0], "stratum": "zufall", "haltung": "1",
             "fokus": "produktivitaet", "_relevanz": "1", "codierer": ""},
            {"segment_id": seg[1], "stratum": "gefiltert", "haltung": "",
             "fokus": "", "_relevanz": "nein", "codierer": ""},
            {"segment_id": seg[2], "stratum": "gefiltert", "haltung": "1",
             "fokus": "produktivitaet", "_relevanz": "ja", "codierer": ""},
        ]
        n_written, _n_skipped = _import_csv(
            db, config, codebuch, raw, tmp_path,
            rows=rows, columns=_IMP_COLS, codierer="anna",
        )
        assert n_written > 0
        pv = db.latest_prompt_version_id()
        cid = db.get_or_create_coder(type="human", name="anna")
        rows_db = list(db.codings_by_coder(coder_id=cid, prompt_version_id=pv))
        rel = {
            int(c["segment_id"]): c["value"]
            for c in rows_db
            if c["variable"] == RELEVANZ_VARIABLE
        }
        # ja/yes/1 -> "1", nein/no/0 -> "0"; stored via the human-coder path.
        assert rel == {seg[0]: "1", seg[1]: "0", seg[2]: "1"}
        var = {
            (int(c["segment_id"]), c["variable"]): c["value"]
            for c in rows_db
            if c["variable"] != RELEVANZ_VARIABLE
        }
        assert (seg[1], "haltung") not in var  # nein row: no variable codings
        assert var[(seg[2], "haltung")] == "1"  # ja (false negative): coded
    finally:
        db.close()


def test_import_relevanz_invalid_value(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        rows = [{"segment_id": seg[0], "stratum": "zufall", "haltung": "",
                 "fokus": "", "_relevanz": "maybe", "codierer": ""}]
        with pytest.raises(KodiakError) as excinfo:
            _import_csv(db, config, codebuch, raw, tmp_path,
                        rows=rows, columns=_IMP_COLS, codierer="anna")
        assert str(excinfo.value) == t("error.review.relevanz_wert", wert="maybe")
    finally:
        db.close()


def test_import_gefiltert_requires_relevanz(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        rows = [{"segment_id": seg[0], "stratum": "gefiltert", "haltung": "",
                 "fokus": "", "_relevanz": "", "codierer": ""}]
        with pytest.raises(KodiakError) as excinfo:
            _import_csv(db, config, codebuch, raw, tmp_path,
                        rows=rows, columns=_IMP_COLS, codierer="anna")
        assert str(excinfo.value) == t("error.review.relevanz_fehlt", zeile=1)
    finally:
        db.close()


def test_import_nein_requires_empty_variables(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        rows = [{"segment_id": seg[0], "stratum": "gefiltert", "haltung": "1",
                 "fokus": "", "_relevanz": "nein", "codierer": ""}]
        with pytest.raises(KodiakError) as excinfo:
            _import_csv(db, config, codebuch, raw, tmp_path,
                        rows=rows, columns=_IMP_COLS, codierer="anna")
        assert str(excinfo.value) == t("error.review.variablen_bei_nein", zeile=1)
    finally:
        db.close()


def test_import_backward_compat_without_relevanz_column(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    cols = ["segment_id", "stratum", "haltung", "fokus", "codierer"]
    try:
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        # No _relevanz column and no gefiltert rows -> still valid (M3 CSVs).
        rows = [{"segment_id": seg[0], "stratum": "zufall", "haltung": "1",
                 "fokus": "produktivitaet", "codierer": ""}]
        n_written, _ = _import_csv(
            db, config, codebuch, raw, tmp_path,
            rows=rows, columns=cols, codierer="anna",
        )
        assert n_written == 2  # haltung + fokus, no _relevanz coding
        pv = db.latest_prompt_version_id()
        cid = db.get_or_create_coder(type="human", name="anna")
        assert not any(
            c["variable"] == RELEVANZ_VARIABLE
            for c in db.codings_by_coder(coder_id=cid, prompt_version_id=pv)
        )
    finally:
        db.close()


def test_import_backward_compat_gefiltert_without_column_fails(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    cols = ["segment_id", "stratum", "haltung", "fokus", "codierer"]
    try:
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        rows = [{"segment_id": seg[0], "stratum": "gefiltert", "haltung": "",
                 "fokus": "", "codierer": ""}]
        with pytest.raises(KodiakError) as excinfo:
            _import_csv(db, config, codebuch, raw, tmp_path,
                        rows=rows, columns=cols, codierer="anna")
        assert str(excinfo.value) == t("error.review.relevanz_fehlt", zeile=1)
    finally:
        db.close()


def test_import_ersetzen_covers_relevanz(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    try:
        seg = sorted(int(s["id"]) for s in db.iter_segments())
        base = [{"segment_id": seg[0], "stratum": "gefiltert", "haltung": "",
                 "fokus": "", "_relevanz": "1", "codierer": ""}]
        _import_csv(db, config, codebuch, raw, tmp_path,
                    rows=base, columns=_IMP_COLS, codierer="anna")
        pv = db.latest_prompt_version_id()
        cid = db.get_or_create_coder(type="human", name="anna")

        def _relevanz_rows():
            return [
                c
                for c in db.codings_by_coder(coder_id=cid, prompt_version_id=pv)
                if c["variable"] == RELEVANZ_VARIABLE
                and int(c["segment_id"]) == seg[0]
            ]

        assert [c["value"] for c in _relevanz_rows()] == ["1"]

        # --ersetzen replaces the stored _relevanz coding.
        repl = [{"segment_id": seg[0], "stratum": "gefiltert", "haltung": "",
                 "fokus": "", "_relevanz": "0", "codierer": ""}]
        _import_csv(db, config, codebuch, raw, tmp_path,
                    rows=repl, columns=_IMP_COLS, codierer="anna", ersetzen=True)
        assert [c["value"] for c in _relevanz_rows()] == ["0"]  # exactly one, updated
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M4 — run_analyze: filter_validierung, timeseries, no _relevanz leak
# --------------------------------------------------------------------------- #
def test_filter_validierung_in_json_without_judgments(tmp_path):
    config = _config(filter_aktiv=True, prozent=50.0)
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        _set_relevance(db, n_relevant=12)  # 12 relevant, 8 discarded
        workflow.run_code(
            db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True
        )
        workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=False,
        )
        data = json.loads((erg / "reliabilitaet.json").read_text(encoding="utf-8"))
        # Filter active but no human _relevanz judgments -> schaetzung None.
        assert data["filter_validierung"] == {"aktiv": True, "schaetzung": None}
        assert result.fn_schaetzung is None
    finally:
        db.close()


def test_no_relevanz_leak_into_reliability_blocks(tmp_path):
    config = _config(filter_aktiv=True, prozent=100.0)
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        _set_relevance(db, n_relevant=12)  # 12 relevant, 8 discarded
        workflow.run_code(
            db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True
        )
        workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)

        # Fill the check list: zufall rows get variables + _relevanz; gefiltert
        # rows get an alternating _relevanz (some false negatives).
        frame = pd.read_csv(erg / "pruefliste.csv", dtype=str, keep_default_na=False)
        for idx, row in frame.iterrows():
            if row["stratum"] == "zufall":
                frame.at[idx, "haltung"] = "1"
                frame.at[idx, "fokus"] = "produktivitaet"
                frame.at[idx, "_relevanz"] = "1"
            else:  # gefiltert
                frame.at[idx, "_relevanz"] = "1" if idx % 2 == 0 else "0"
        filled = erg / "filled.csv"
        frame.to_csv(filled, index=False, encoding="utf-8")
        workflow.import_review_csv(
            db, config, codebuch, path=filled, codierer="anna",
            ersetzen=False, codebuch_raw=raw,
        )

        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=False,
        )
        data = json.loads((erg / "reliabilitaet.json").read_text(encoding="utf-8"))
        # The reserved _relevanz variable must never surface as an alpha block.
        for block in ("reportable_llm", "diagnostic_llm"):
            assert RELEVANZ_VARIABLE not in data[block]["variablen"]
        if "reportable_human_vs_llm" in data:
            assert RELEVANZ_VARIABLE not in data["reportable_human_vs_llm"]["variablen"]
        # The FN estimate is produced from the human _relevanz judgments.
        assert result.fn_schaetzung is not None
        assert data["filter_validierung"]["aktiv"] is True
        assert data["filter_validierung"]["schaetzung"] is not None
    finally:
        db.close()


def test_run_analyze_timeseries_produced_and_absent(tmp_path):
    # zeiteinheit=monat over dated example data -> zeitreihe.csv written.
    config = _config(zeiteinheit="monat")
    db, codebuch, raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=False,
        )
        assert result.zeitreihe_pfad is not None
        assert (erg / "zeitreihe.csv").exists()
    finally:
        db.close()


def test_run_analyze_no_timeseries_when_keine(tmp_path):
    # zeiteinheit=keine -> no zeitreihe.csv (AC #8 wiring, must be absent).
    config = _config()  # default zeiteinheit "keine"
    db, codebuch, raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=False,
        )
        assert result.zeitreihe_pfad is None
        assert not (erg / "zeitreihe.csv").exists()
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M4 — run_filter delegate + snapshots + run_code snapshots/log
# --------------------------------------------------------------------------- #
def test_run_filter_writes_snapshots_and_skips_on_resume(tmp_path):
    config = _config(
        filter_aktiv=True, filter_methode="llm", filter_modell="filter-mock"
    )
    db, codebuch, _raw = _imported_segmented(tmp_path, config)
    log_dir = tmp_path / "ergebnisse" / "log"
    try:
        res = workflow.run_filter(
            db, config, codebuch, env={}, force_mock=True, log_dir=log_dir
        )
        assert res.n_geprueft == 20
        assert list(log_dir.glob("config_*.yaml"))
        assert list(log_dir.glob("codebuch_*.yaml"))
        assert list(log_dir.glob("filter_*.jsonl"))  # relevance JSONL audit log

        # Resume with nothing left to decide writes no new snapshot pair.
        for f in list(log_dir.glob("config_*.yaml")) + list(
            log_dir.glob("codebuch_*.yaml")
        ):
            f.unlink()
        res2 = workflow.run_filter(
            db, config, codebuch, env={}, force_mock=True, log_dir=log_dir
        )
        assert res2.n_geprueft == 0
        assert res2.n_uebersprungen == 20
        assert not list(log_dir.glob("config_*.yaml"))
        assert not list(log_dir.glob("codebuch_*.yaml"))
    finally:
        db.close()


def test_run_filter_snapshot_skipped_on_invalid_config(tmp_path):
    # aktiv but no methode -> validate raises before any snapshot is written.
    config = _config(filter_aktiv=True)  # methode None
    db, codebuch, _raw = _imported_segmented(tmp_path, config)
    log_dir = tmp_path / "ergebnisse" / "log"
    try:
        with pytest.raises(KonfigurationsFehler):
            workflow.run_filter(
                db, config, codebuch, env={}, force_mock=True, log_dir=log_dir
            )
        assert not log_dir.exists() or not list(log_dir.glob("config_*.yaml"))
    finally:
        db.close()


def test_run_code_writes_snapshots_and_run_log(tmp_path):
    config = _config()
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    log_dir = tmp_path / "ergebnisse" / "log"
    try:
        workflow.run_code(
            db, config, codebuch, codebuch_raw=raw, env={}, force_mock=True,
            log_dir=log_dir,
        )
        assert list(log_dir.glob("config_*.yaml"))
        assert list(log_dir.glob("codebuch_*.yaml"))
        assert list(log_dir.glob("lauf_*.jsonl"))  # per-run raw-response log
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M4 — pilot gating
# --------------------------------------------------------------------------- #
def test_run_pilot_filter_ausstehend_and_relevant_only(tmp_path):
    config = _config(filter_aktiv=True)
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        # Guard: pilot refuses while segments are undecided.
        with pytest.raises(KodiakError) as excinfo:
            workflow.run_pilot(
                db, config, codebuch, codebuch_raw=raw, env={},
                ergebnisse=erg, n=5, force_mock=True,
            )
        assert str(excinfo.value) == t("error.coding.filter_ausstehend", n=20)

        seg_ids = _set_relevance(db, n_relevant=10)
        relevant_ids = set(seg_ids[:10])
        result = workflow.run_pilot(
            db, config, codebuch, codebuch_raw=raw, env={},
            ergebnisse=erg, n=6, force_mock=True,
        )
        # The pilot sample is drawn from the relevant population only.
        assert set(result.sample_ids) <= relevant_ids
        assert len(result.sample_ids) == 6
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# M5 — prompt-stability integration into run_analyze + fallback hardening
# --------------------------------------------------------------------------- #
def test_run_analyze_includes_stability_when_present(tmp_path):
    db, codebuch, raw = _coded_project(tmp_path, _config())
    config = _config()
    erg = tmp_path / "ergebnisse"
    try:
        # A stability run writes ergebnisse/stabilitaet.json (+ paraphrase file).
        stab = stability.run_stability(
            db, config, codebuch, codebuch_raw=raw, env={},
            project_dir=tmp_path, ergebnisse=erg, n=6, force_mock=True,
        )
        assert stab.json_path is not None and stab.json_path.exists()

        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            project_dir=tmp_path,
        )
        # Analyze reports on the MAIN prompt version, never a paraphrase one.
        assert result.prompt_version_id == db.latest_prompt_version_id(
            template_text=render_template_text()
        )
        assert result.used_fallback_version is False

        # reliabilitaet.json embeds the stability payload verbatim.
        summary = json.loads((erg / "reliabilitaet.json").read_text("utf-8"))
        assert "prompt_stabilitaet" in summary
        file_payload = json.loads(stab.json_path.read_text("utf-8"))
        assert summary["prompt_stabilitaet"] == file_payload

        # Both rendered reports show the diagnostic section.
        html = (erg / "reliabilitaet.html").read_text("utf-8")
        assert t("report.stab.titel") in html
        md = (erg / "methodenbericht.md").read_text("utf-8")
        assert t("mb.stab.titel") in md

        # Exports contain only the main-pv codings, never a paraphrase-pv row.
        # 20 segments x 2 coders x 2 variables = 80.
        ds = pd.read_csv(erg / "datensatz.csv", dtype=str, keep_default_na=False)
        assert len(ds) == 80
    finally:
        db.close()


def test_run_analyze_without_stability_has_no_section(tmp_path):
    db, codebuch, raw = _coded_project(tmp_path, _config())
    config = _config()
    erg = tmp_path / "ergebnisse"
    try:
        workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            project_dir=tmp_path,
        )
        summary = json.loads((erg / "reliabilitaet.json").read_text("utf-8"))
        assert "prompt_stabilitaet" not in summary
        assert t("report.stab.titel") not in (erg / "reliabilitaet.html").read_text("utf-8")
        assert t("mb.stab.titel") not in (erg / "methodenbericht.md").read_text("utf-8")
    finally:
        db.close()


def test_analyze_fallback_skips_paraphrase_versions(tmp_path):
    """A hash-mismatch analyze must fall back to the main pv, not a paraphrase pv."""
    db, codebuch, raw = _coded_project(tmp_path, _config())
    config = _config()
    erg = tmp_path / "ergebnisse"
    try:
        main_pv = db.latest_prompt_version_id()
        # Stability creates paraphrase prompt versions that are strictly newer.
        stability.run_stability(
            db, config, codebuch, codebuch_raw=raw, env={},
            project_dir=tmp_path, ergebnisse=erg, n=6, force_mock=True,
        )
        assert db.latest_prompt_version_id() > main_pv  # a paraphrase pv is newest
        # Scoped lookup ignores paraphrase versions -> the main pv.
        assert db.latest_prompt_version_id(
            template_text=render_template_text()
        ) == main_pv

        # Analyze against a DIFFERENT codebook text (hash mismatch) -> fallback.
        other_raw = raw + "\n# a comment that changes the codebook hash\n"
        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=other_raw, ergebnisse=erg,
            project_dir=tmp_path,
        )
        assert result.used_fallback_version is True
        # The fallback is the MAIN pv, never one of the paraphrase versions.
        assert result.prompt_version_id == main_pv
    finally:
        db.close()
