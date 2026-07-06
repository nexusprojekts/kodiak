"""Tests for kodiak.aggregate (bucket_date + time-series build/export).

Mini SQLite projects are built directly through the public ``Database`` API and
never touch the network. The shipped example codebook supplies real variable
types (``haltung`` ordinal, ``fokus`` nominal). ``config`` is a light duck-typed
stub carrying only the attributes ``build_timeseries`` reads.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from kodiak.aggregate import bucket_date, build_timeseries, export_timeseries
from kodiak.config import RELEVANZ_VARIABLE, KodiakError, load_codebuch
from kodiak.db import Database

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _seg(position: int, char_start: int, char_end: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(
        position=position, char_start=char_start, char_end=char_end, text=text
    )


def _cfg(
    *,
    zeiteinheit: str = "monat",
    datumsfeld: str | None = None,
    filter_aktiv: bool = False,
    externe_reihen=(),
) -> SimpleNamespace:
    return SimpleNamespace(
        auswertung=SimpleNamespace(
            zeiteinheit=zeiteinheit,
            datumsfeld=datumsfeld,
            externe_reihen=list(externe_reihen),
        ),
        relevanzfilter=SimpleNamespace(aktiv=filter_aktiv),
    )


def _build_ts_db(tmp_path: Path):
    """A tiny coded project with three dated + one undated segment.

    Returns ``(db, codebuch, pv_id, seg_ids)``. Codebook consensus wiring::

        2024-01  seg1  haltung 2/2 -> 2      fokus produktivitaet/produktivitaet
        2024-01  seg2  haltung 0/0 -> 0      fokus soziales/produktivitaet (tie!)
        2024-02  seg3  haltung 2/2 -> 2      fokus soziales/soziales
        (none)   seg4  haltung 1/1 -> 1      (undated, excluded)

    Plus noise that must never enter the aggregate: an invalid LLM coding, a
    human coding, and a human ``_relevanz`` coding on seg3.
    """
    codebuch = load_codebuch(EXAMPLES / "beispiel_codebuch.yaml")
    db = Database(tmp_path / "projekt.db")
    db.init_schema()

    d1 = db.insert_document(source_id="d1", title=None, date="2024-01-10", text="t1", meta={})
    d2 = db.insert_document(source_id="d2", title=None, date="2024-01-25", text="t2", meta={})
    d3 = db.insert_document(source_id="d3", title=None, date="2024-02-05", text="t3", meta={})
    d4 = db.insert_document(source_id="d4", title=None, date=None, text="t4", meta={})
    s1 = db.insert_segments(d1, [_seg(0, 0, 2, "t1")])[0]
    s2 = db.insert_segments(d2, [_seg(0, 0, 2, "t2")])[0]
    s3 = db.insert_segments(d3, [_seg(0, 0, 2, "t3")])[0]
    s4 = db.insert_segments(d4, [_seg(0, 0, 2, "t4")])[0]

    a = db.get_or_create_coder(type="llm", name="mock-a", provider="mock", model="m")
    b = db.get_or_create_coder(type="llm", name="mock-b", provider="mock", model="m")
    h = db.get_or_create_coder(type="human", name="human-1")

    pv = db.get_or_create_prompt_version(hash="h1", template_text="T", codebook_yaml="raw")
    run_a = db.create_run(coder_id=a, prompt_version_id=pv)
    run_b = db.create_run(coder_id=b, prompt_version_id=pv)
    run_h = db.create_run(coder_id=h, prompt_version_id=pv)

    def code(seg, coder, run, var, val, valid=True):
        db.insert_coding(
            segment_id=seg, coder_id=coder, run_id=run, prompt_version_id=pv,
            variable=var, value=val, quotes=["t"], rationale=None,
            raw_response="{}", valid=valid, error=None,
        )

    code(s1, a, run_a, "haltung", "2"); code(s1, b, run_b, "haltung", "2")
    code(s1, a, run_a, "fokus", "produktivitaet"); code(s1, b, run_b, "fokus", "produktivitaet")

    code(s2, a, run_a, "haltung", "0"); code(s2, b, run_b, "haltung", "0")
    code(s2, a, run_a, "fokus", "soziales"); code(s2, b, run_b, "fokus", "produktivitaet")

    code(s3, a, run_a, "haltung", "2"); code(s3, b, run_b, "haltung", "2")
    code(s3, a, run_a, "fokus", "soziales"); code(s3, b, run_b, "fokus", "soziales")

    # Noise: invalid LLM coding, human coding, human _relevanz coding.
    code(s3, b, run_b, "fokus", "erfundenes", valid=False)
    code(s3, h, run_h, "haltung", "0")
    code(s3, h, run_h, RELEVANZ_VARIABLE, "1")

    # Undated segment gets valid codings too — must stay out of every bucket.
    code(s4, a, run_a, "haltung", "1"); code(s4, b, run_b, "haltung", "1")

    return db, codebuch, pv, {"s1": s1, "s2": s2, "s3": s3, "s4": s4}


# --------------------------------------------------------------------------- #
# bucket_date
# --------------------------------------------------------------------------- #
def test_bucket_date_monat():
    assert bucket_date("2024-03-15", "monat") == "2024-03"
    assert bucket_date("2024-01-01", "monat") == "2024-01"


def test_bucket_date_jahr():
    assert bucket_date("2024-07-09", "jahr") == "2024"


def test_bucket_date_quartal():
    assert bucket_date("2024-01-15", "quartal") == "2024-Q1"
    assert bucket_date("2024-04-01", "quartal") == "2024-Q2"
    assert bucket_date("2024-09-30", "quartal") == "2024-Q3"
    assert bucket_date("2024-12-31", "quartal") == "2024-Q4"


def test_bucket_date_woche():
    # 2024-01-01 is a Monday -> ISO week 1.
    assert bucket_date("2024-01-01", "woche") == "2024-W01"
    assert bucket_date("2024-01-08", "woche") == "2024-W02"


def test_bucket_date_woche_year_boundary():
    # 2024-12-30 is a Monday belonging to ISO week 1 of 2025 (ISO-year rollover).
    assert bucket_date("2024-12-30", "woche") == "2025-W01"
    # 2023-01-01 is a Sunday belonging to ISO week 52 of 2022.
    assert bucket_date("2023-01-01", "woche") == "2022-W52"


def test_bucket_date_keine_raises():
    with pytest.raises(ValueError):
        bucket_date("2024-01-01", "keine")


def test_bucket_date_bad_format_raises():
    with pytest.raises(ValueError):
        bucket_date("not-a-date", "monat")


# --------------------------------------------------------------------------- #
# build_timeseries — hand-computed
# --------------------------------------------------------------------------- #
def test_build_timeseries_columns_and_values(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    df, warnungen = build_timeseries(db, _cfg(zeiteinheit="monat"), cb, prompt_version_id=pv)

    # Exact contract column order (filter inactive -> no n_relevant/salienz).
    assert list(df.columns) == [
        "zeiteinheit", "n_segmente",
        "haltung_mittelwert", "haltung_n",
        "fokus_anteil_produktivitaet", "fokus_anteil_soziales",
        "fokus_anteil_lebensqualitaet", "fokus_n",
    ]

    # Two buckets, sorted ascending; undated seg4 excluded.
    assert list(df["zeiteinheit"]) == ["2024-01", "2024-02"]

    jan = df.iloc[0]
    assert jan["n_segmente"] == 2
    # haltung consensus 2 (seg1) and 0 (seg2) -> mean 1.0 over 2 segments.
    assert jan["haltung_mittelwert"] == 1.0
    assert jan["haltung_n"] == 2
    # fokus: seg1 -> produktivitaet; seg2 tie -> ambiguous, excluded. n = 1.
    assert jan["fokus_n"] == 1
    assert jan["fokus_anteil_produktivitaet"] == 1.0
    assert jan["fokus_anteil_soziales"] == 0.0
    assert jan["fokus_anteil_lebensqualitaet"] == 0.0

    feb = df.iloc[1]
    assert feb["n_segmente"] == 1
    assert feb["haltung_mittelwert"] == 2.0  # human 0 excluded
    assert feb["haltung_n"] == 1
    assert feb["fokus_n"] == 1
    assert feb["fokus_anteil_soziales"] == 1.0
    assert feb["fokus_anteil_produktivitaet"] == 0.0

    # Undated warning for the single undated segment (seg4).
    assert len(warnungen) == 1
    assert "1" in warnungen[0]
    db.close()


def test_build_timeseries_salience_and_null_relevance(tmp_path):
    db, cb, pv, ids = _build_ts_db(tmp_path)
    # s1 + s3 relevant; s2 left NULL (offen) -> counts as NOT relevant.
    db.set_relevance(segment_id=ids["s1"], relevant=True, source="llm")
    db.set_relevance(segment_id=ids["s3"], relevant=True, source="llm")

    df, _ = build_timeseries(
        db, _cfg(zeiteinheit="monat", filter_aktiv=True), cb, prompt_version_id=pv
    )
    assert list(df.columns)[:4] == ["zeiteinheit", "n_segmente", "n_relevant", "salienz"]

    jan = df.iloc[0]
    assert jan["n_segmente"] == 2      # s1 + s2
    assert jan["n_relevant"] == 1      # only s1; s2 NULL -> not relevant
    assert jan["salienz"] == 0.5

    feb = df.iloc[1]
    assert feb["n_segmente"] == 1
    assert feb["n_relevant"] == 1
    assert feb["salienz"] == 1.0
    db.close()


def test_build_timeseries_meta_json_datumsfeld(tmp_path):
    cb = load_codebuch(EXAMPLES / "beispiel_codebuch.yaml")
    db = Database(tmp_path / "p.db")
    db.init_schema()
    # doc date is None but meta carries the date; a sibling lacks the field.
    d1 = db.insert_document(
        source_id="m1", title=None, date=None, text="x", meta={"erschienen": "2024-03-15"}
    )
    d2 = db.insert_document(
        source_id="m2", title=None, date=None, text="y", meta={"quelle": "forum"}
    )
    s1 = db.insert_segments(d1, [_seg(0, 0, 1, "x")])[0]
    s2 = db.insert_segments(d2, [_seg(0, 0, 1, "y")])[0]
    a = db.get_or_create_coder(type="llm", name="a", provider="mock", model="m")
    pv = db.get_or_create_prompt_version(hash="h", template_text="T", codebook_yaml="r")
    run = db.create_run(coder_id=a, prompt_version_id=pv)
    for seg in (s1, s2):
        db.insert_coding(
            segment_id=seg, coder_id=a, run_id=run, prompt_version_id=pv,
            variable="haltung", value="1", quotes=[], rationale=None,
            raw_response="{}", valid=True, error=None,
        )

    df, warnungen = build_timeseries(
        db, _cfg(zeiteinheit="monat", datumsfeld="erschienen"), cb, prompt_version_id=pv
    )
    # Only the meta-dated segment buckets; the other is undated.
    assert list(df["zeiteinheit"]) == ["2024-03"]
    assert df.iloc[0]["n_segmente"] == 1
    assert len(warnungen) == 1  # d2 has no 'erschienen' key
    db.close()


# --------------------------------------------------------------------------- #
# External series
# --------------------------------------------------------------------------- #
def test_external_series_merge(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    extern = tmp_path / "trend.csv"
    extern.write_text(
        "datum,wert\n2024-01-05,10\n2024-01-20,20\n2024-02-10,100\n2024-03-01,999\n",
        encoding="utf-8",
    )
    config = _cfg(
        zeiteinheit="monat",
        externe_reihen=[SimpleNamespace(datei="trend.csv", name="google_trends")],
    )
    df, warnungen = build_timeseries(
        db, config, cb, prompt_version_id=pv, project_dir=tmp_path
    )
    assert "google_trends" in df.columns
    assert list(df.columns)[-1] == "google_trends"  # external appended last
    # 2024-01 mean of 10 and 20 -> 15.0; 2024-02 -> 100.0; 2024-03 ignored (no segment).
    assert df.set_index("zeiteinheit")["google_trends"]["2024-01"] == 15.0
    assert df.set_index("zeiteinheit")["google_trends"]["2024-02"] == 100.0
    # Success -> no reihe-related warning mentions this series (only the
    # undated-segment warning is expected here).
    assert all("google_trends" not in w for w in warnungen)
    db.close()


def test_external_series_missing_file_warns(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    config = _cfg(
        zeiteinheit="monat",
        externe_reihen=[SimpleNamespace(datei="does_not_exist.csv", name="x")],
    )
    df, warnungen = build_timeseries(
        db, config, cb, prompt_version_id=pv, project_dir=tmp_path
    )
    assert "x" not in df.columns
    assert any("does_not_exist.csv" in w and "x" in w for w in warnungen)
    db.close()


def test_external_series_wrong_columns_raises(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    bad = tmp_path / "bad.csv"
    bad.write_text("date,value\n2024-01-01,5\n", encoding="utf-8")
    config = _cfg(
        zeiteinheit="monat",
        externe_reihen=[SimpleNamespace(datei="bad.csv", name="reihe")],
    )
    with pytest.raises(KodiakError):
        build_timeseries(db, config, cb, prompt_version_id=pv, project_dir=tmp_path)
    db.close()


# --------------------------------------------------------------------------- #
# export_timeseries
# --------------------------------------------------------------------------- #
def test_export_timeseries_writes_csv(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    out_dir = tmp_path / "ergebnisse"
    path, warnungen = export_timeseries(
        db, _cfg(zeiteinheit="monat"), cb,
        prompt_version_id=pv, project_dir=tmp_path, out_dir=out_dir,
    )
    assert path is not None
    assert path.name == "zeitreihe.csv"
    assert path.exists()

    df = pd.read_csv(path, encoding="utf-8")
    assert list(df["zeiteinheit"]) == ["2024-01", "2024-02"]
    # Point decimals in the written file (not comma decimals).
    assert "1.0" in path.read_text(encoding="utf-8")
    assert len(warnungen) == 1  # undated seg4
    db.close()


def test_export_timeseries_keine_writes_nothing(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    out_dir = tmp_path / "ergebnisse"
    path, warnungen = export_timeseries(
        db, _cfg(zeiteinheit="keine"), cb,
        prompt_version_id=pv, project_dir=tmp_path, out_dir=out_dir,
    )
    assert path is None
    assert warnungen == []
    # The file must be ABSENT, not merely skipped (CSV and Parquet).
    assert not (out_dir / "zeitreihe.csv").exists()
    assert not (out_dir / "zeitreihe.parquet").exists()
    db.close()


# --------------------------------------------------------------------------- #
# Parquet twin (plan §8.8)
# --------------------------------------------------------------------------- #
def test_export_timeseries_writes_parquet_when_monat(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    out_dir = tmp_path / "ergebnisse"
    path, _ = export_timeseries(
        db, _cfg(zeiteinheit="monat"), cb,
        prompt_version_id=pv, project_dir=tmp_path, out_dir=out_dir,
    )
    # The returned path stays the CSV; a Parquet twin sits next to it.
    assert path.name == "zeitreihe.csv"
    pq_path = out_dir / "zeitreihe.parquet"
    assert pq_path.exists()

    pq = pd.read_parquet(pq_path)
    csv = pd.read_csv(path, encoding="utf-8")
    assert list(pq.columns) == list(csv.columns)
    assert list(pq["zeiteinheit"]) == ["2024-01", "2024-02"]
    # Numeric consensus values survive the Parquet round-trip.
    assert pq.set_index("zeiteinheit")["haltung_mittelwert"]["2024-01"] == 1.0
    db.close()


def test_export_timeseries_keine_writes_no_parquet(tmp_path):
    db, cb, pv, _ = _build_ts_db(tmp_path)
    out_dir = tmp_path / "ergebnisse"
    export_timeseries(
        db, _cfg(zeiteinheit="keine"), cb,
        prompt_version_id=pv, project_dir=tmp_path, out_dir=out_dir,
    )
    assert not (out_dir / "zeitreihe.parquet").exists()
    db.close()
