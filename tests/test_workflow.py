"""Unit tests for the shared orchestration layer :mod:`kodiak.workflow`.

These exercise the workflow functions directly (no CLI, no argparse), on a
scratch project whose corpus is the shipped ``examples/`` fixtures with two
``mock`` coders. See docs/dev/M2_CONTRACT.md §3 (the module contract) and §7
(this test plan).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from kodiak import workflow
from kodiak.config import (
    Config,
    ImportConfig,
    KodiakError,
    KonfigurationsFehler,
    ModellConfig,
    ProjektConfig,
    PruefungConfig,
    SegmentierungConfig,
    codebuch_from_yaml,
    load_codebuch,
    read_codebuch_raw,
)
from kodiak.db import Database
from kodiak.i18n import t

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
) -> Config:
    """Build a validated Config directly (independent of the YAML writer).

    The ``prozent``/``min_n``/``dissens`` defaults reproduce the M2 default
    ``PruefungConfig``, so existing callers are unaffected.
    """
    kwargs: dict = {
        "projekt": ProjektConfig(name="wf-test"),
        "modelle": [ModellConfig(name=n, provider="mock") for n in models],
        "segmentierung": SegmentierungConfig(strategie="ganzer_text"),
        "pruefung": PruefungConfig(
            stichprobe_prozent=prozent,
            stichprobe_min_n=min_n,
            dissens_faelle_einschliessen=dissens,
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
# run_analyze — non-empty reports, files written, no fallback, no warnings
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
            db, config, codebuch, codebuch_raw=raw, ergebnisse=ergebnisse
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

        # Active codebook was coded -> no fallback, no warnings.
        assert result.used_fallback_version is False
        assert result.warnings == []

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
            db, config, codebuch, codebuch_raw=raw, ergebnisse=ergebnisse
        )

        assert t("cli.analyze.warn_no_random_sample") in result.warnings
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
        # pruefliste.csv column layout unchanged (M1 contract).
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


def test_run_analyze_two_humans_no_warning_with_html(tmp_path):
    config = _config(prozent=30.0)
    db, codebuch, raw = _coded_project(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        workflow.draw_review_sample(db, config, codebuch, ergebnisse=erg)
        _fill_and_import_humans(db, config, codebuch, raw, erg, ["anna", "bea"])
        result = workflow.run_analyze(
            db, config, codebuch, codebuch_raw=raw, ergebnisse=erg,
            html_reports=True,
        )
        assert result.confusion
        assert t("workflow.analyze.warn_few_humans") not in result.warnings
        # HTML reports written (existence only; content is test_reports' job).
        assert result.report_html is not None and result.report_html.exists()
        assert result.document_reports
        assert (erg / "reliabilitaet.html").exists()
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
