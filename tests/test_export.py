"""Tests for kodiak.export (consensus + long/wide CSV export).

These build a small SQLite database through the public ``Database`` API and
never touch the network. The codebook is loaded from the shipped example so the
variable types (``haltung`` ordinal, ``fokus`` nominal) are real.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from kodiak.config import RELEVANZ_VARIABLE, load_codebuch
from kodiak.db import Database
from kodiak.export import consensus, export_all, export_long, export_wide

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


# --------------------------------------------------------------------------- #
# consensus
# --------------------------------------------------------------------------- #
def test_consensus_nominal_clear_mode():
    assert consensus(["a", "a", "b"], "nominal") == ("a", True)


def test_consensus_nominal_tie():
    value, eindeutig = consensus(["a", "b"], "nominal")
    assert value in ("a", "b")
    assert value == "a"  # first in sorted order
    assert eindeutig is False


def test_consensus_ordinal_integer_median():
    assert consensus(["0", "1", "2"], "ordinal") == ("1", True)


def test_consensus_ordinal_even_split_non_integer_median():
    value, eindeutig = consensus(["0", "3"], "ordinal")
    assert eindeutig is False
    # non-integer median 1.5 -> median_low -> 0
    assert value == "0"


def test_consensus_empty():
    assert consensus([], "nominal") == (None, False)
    assert consensus([], "ordinal") == (None, False)


# --------------------------------------------------------------------------- #
# Fixtures / DB builder
# --------------------------------------------------------------------------- #
def _seg(position: int, char_start: int, char_end: int, text: str) -> SimpleNamespace:
    """A duck-typed Segment for Database.insert_segments."""
    return SimpleNamespace(
        position=position, char_start=char_start, char_end=char_end, text=text
    )


def _build_db(tmp_path: Path, *, with_dates: bool):
    """Create a tiny coded project db and return (db, codebuch, pv_id)."""
    codebuch = load_codebuch(EXAMPLES / "beispiel_codebuch.yaml")
    db = Database(tmp_path / "projekt.db")
    db.init_schema()

    date1 = "2024-01-10" if with_dates else None
    date2 = "2024-02-20" if with_dates else None
    doc1 = db.insert_document(
        source_id="d1", title=None, date=date1,
        text="Homeoffice spart Zeit. Bürofläche wird knapp.", meta={"quelle": "forum"},
    )
    doc2 = db.insert_document(
        source_id="d2", title=None, date=date2,
        text="Der Austausch fehlt völlig im Team.", meta={"quelle": "kommentar"},
    )
    seg1 = db.insert_segments(doc1, [_seg(0, 0, 45, "Homeoffice spart Zeit. Bürofläche wird knapp.")])[0]
    seg2 = db.insert_segments(doc2, [_seg(0, 0, 35, "Der Austausch fehlt völlig im Team.")])[0]

    coder_a = db.get_or_create_coder(type="llm", name="mock-a", provider="mock", model="m")
    coder_b = db.get_or_create_coder(type="llm", name="mock-b", provider="mock", model="m")

    pv = db.get_or_create_prompt_version(
        hash="abc123", template_text="TPL", codebook_yaml="raw"
    )
    run_a = db.create_run(coder_id=coder_a, prompt_version_id=pv)
    run_b = db.create_run(coder_id=coder_b, prompt_version_id=pv)

    def code(seg, coder, run, variable, value, valid=True, error=None, quotes=None):
        db.insert_coding(
            segment_id=seg, coder_id=coder, run_id=run, prompt_version_id=pv,
            variable=variable, value=value, quotes=quotes or ["Homeoffice spart Zeit"],
            rationale="Begründung mit Umlaut ä.", raw_response="{}",
            valid=valid, error=error,
        )

    # seg1: both coders agree on haltung=2, disagree on fokus.
    code(seg1, coder_a, run_a, "haltung", "2")
    code(seg1, coder_b, run_b, "haltung", "2")
    code(seg1, coder_a, run_a, "fokus", "produktivitaet")
    code(seg1, coder_b, run_b, "fokus", "soziales")

    # seg2: haltung split 0 / 2 (even -> non-integer median), fokus agree.
    code(seg2, coder_a, run_a, "haltung", "0")
    code(seg2, coder_b, run_b, "haltung", "2")
    code(seg2, coder_a, run_a, "fokus", "soziales")
    # one invalid coding kept in the long export
    code(seg2, coder_b, run_b, "fokus", "erfundenes_thema",
         valid=False, error="Wert nicht im Codebuch.")

    return db, codebuch, pv


# --------------------------------------------------------------------------- #
# export_long
# --------------------------------------------------------------------------- #
def test_export_long(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    out_dir = tmp_path / "ergebnisse"
    path = export_long(db, codebuch, prompt_version_id=pv, out_dir=out_dir)

    assert path.exists()
    assert path.name == "datensatz.csv"

    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
    expected_cols = {
        "segment_id", "document_id", "source_id", "position", "char_start",
        "char_end", "datum", "coder_name", "coder_type", "provider", "model",
        "variable", "value", "valid", "belege", "begruendung", "repeat_index",
        "prompt_version_hash",
    }
    assert expected_cols.issubset(set(df.columns))

    # 8 codings inserted (valid + invalid)
    assert len(df) == 8
    # invalid row present
    assert "0" in set(df["valid"])
    assert "1" in set(df["valid"])
    # umlauts round-trip through UTF-8
    assert any("ä" in b for b in df["begruendung"])
    # belege joined with " || " separator survives (single quote here)
    assert (df["belege"] != "").any()
    # prompt hash present
    assert set(df["prompt_version_hash"]) == {"abc123"}
    db.close()


def test_export_long_umlaut_bytes_are_utf8(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    path = export_long(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")
    raw = path.read_bytes()
    assert "ä".encode("utf-8") in raw
    db.close()


# --------------------------------------------------------------------------- #
# export_wide
# --------------------------------------------------------------------------- #
def test_export_wide(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    path = export_wide(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "ergebnisse")

    assert path.exists()
    assert path.name == "datensatz_wide.csv"

    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
    # one row per segment
    assert len(df) == db.count_segments() == 2

    for var in ("haltung", "fokus"):
        assert f"konsens__{var}" in df.columns
        assert f"konsens_eindeutig__{var}" in df.columns

    # per-coder columns exist
    assert "mock-a__haltung" in df.columns
    assert "mock-b__fokus" in df.columns

    # seg1 (row 0): haltung agreement 2 -> unique consensus
    row1 = df[df["segment_id"] == str(1)].iloc[0]
    assert row1["konsens__haltung"] == "2"
    assert row1["konsens_eindeutig__haltung"] == "True"
    # fokus disagreement (tie) -> not unique
    assert row1["konsens_eindeutig__fokus"] == "False"

    # seg2 (row 1): haltung 0/2 -> median 1.0 integer -> "1", unique
    row2 = df[df["segment_id"] == str(2)].iloc[0]
    assert row2["konsens__haltung"] == "1"
    assert row2["konsens_eindeutig__haltung"] == "True"
    db.close()


# --------------------------------------------------------------------------- #
# Date optional (AC#8)
# --------------------------------------------------------------------------- #
def test_export_dates_optional(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=False)
    long_path = export_long(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")
    wide_path = export_wide(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")

    long_df = pd.read_csv(long_path, dtype=str, keep_default_na=False)
    wide_df = pd.read_csv(wide_path, dtype=str, keep_default_na=False)
    assert "datum" not in long_df.columns
    assert "datum" not in wide_df.columns
    # still succeeds with rows
    assert len(long_df) == 8
    assert len(wide_df) == 2
    db.close()


def test_export_dates_present_has_datum_column(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    long_path = export_long(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")
    long_df = pd.read_csv(long_path, dtype=str, keep_default_na=False)
    assert "datum" in long_df.columns
    assert "2024-01-10" in set(long_df["datum"])
    db.close()


# --------------------------------------------------------------------------- #
# export_all
# --------------------------------------------------------------------------- #
def test_export_all_returns_four_paths(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    paths = export_all(db, None, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")
    # M5 §8.8: CSV twins plus their Parquet siblings, in fixed order.
    assert len(paths) == 4
    assert [p.name for p in paths] == [
        "datensatz.csv",
        "datensatz_wide.csv",
        "datensatz.parquet",
        "datensatz_wide.parquet",
    ]
    assert all(p.exists() for p in paths)
    db.close()


# --------------------------------------------------------------------------- #
# Parquet twins (plan §8.8)
# --------------------------------------------------------------------------- #
def _norm(df: pd.DataFrame) -> list[list[str]]:
    """String-normalize a DataFrame (NaN/None -> "") for value comparison."""
    return df.astype(object).where(df.notna(), "").astype(str).values.tolist()


def test_export_long_writes_parquet_roundtrip(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    out_dir = tmp_path / "ergebnisse"
    csv_path = export_long(db, codebuch, prompt_version_id=pv, out_dir=out_dir)

    pq_path = out_dir / "datensatz.parquet"
    assert pq_path.exists()

    pq = pd.read_parquet(pq_path)
    csv = pd.read_csv(csv_path, dtype=str, keep_default_na=False, encoding="utf-8")
    # Same columns, same row count, same values (normalized to strings).
    assert list(pq.columns) == list(csv.columns)
    assert len(pq) == len(csv) == 8
    assert _norm(pq) == _norm(csv)
    db.close()


def test_export_wide_writes_parquet_roundtrip(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    out_dir = tmp_path / "ergebnisse"
    csv_path = export_wide(db, codebuch, prompt_version_id=pv, out_dir=out_dir)

    pq_path = out_dir / "datensatz_wide.parquet"
    assert pq_path.exists()

    pq = pd.read_parquet(pq_path)
    csv = pd.read_csv(csv_path, dtype=str, keep_default_na=False, encoding="utf-8")
    assert list(pq.columns) == list(csv.columns)
    assert len(pq) == len(csv) == 2
    assert _norm(pq) == _norm(csv)
    db.close()


def test_export_parquet_roundtrip_with_none_dates(tmp_path):
    # AC#8: date-free path — no datum column, and None values still round-trip.
    db, codebuch, pv = _build_db(tmp_path, with_dates=False)
    out_dir = tmp_path / "ergebnisse"
    long_csv = export_long(db, codebuch, prompt_version_id=pv, out_dir=out_dir)
    wide_csv = export_wide(db, codebuch, prompt_version_id=pv, out_dir=out_dir)

    long_pq = pd.read_parquet(out_dir / "datensatz.parquet")
    wide_pq = pd.read_parquet(out_dir / "datensatz_wide.parquet")
    assert "datum" not in long_pq.columns
    assert "datum" not in wide_pq.columns
    assert _norm(long_pq) == _norm(
        pd.read_csv(long_csv, dtype=str, keep_default_na=False)
    )
    assert _norm(wide_pq) == _norm(
        pd.read_csv(wide_csv, dtype=str, keep_default_na=False)
    )
    db.close()


# --------------------------------------------------------------------------- #
# _relevanz exclusion (M4 §1.6)
# --------------------------------------------------------------------------- #
def _add_relevanz_coding(db, pv, *, segment_id: int, value: str = "1"):
    """Insert one human ``_relevanz`` coding via the human-coder path."""
    h = db.get_or_create_coder(type="human", name="human-rel")
    run_h = db.create_run(coder_id=h, prompt_version_id=pv)
    db.insert_coding(
        segment_id=segment_id, coder_id=h, run_id=run_h, prompt_version_id=pv,
        variable=RELEVANZ_VARIABLE, value=value, quotes=[], rationale=None,
        raw_response="", valid=True, error=None,
    )
    return h


def test_export_long_excludes_relevanz(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    _add_relevanz_coding(db, pv, segment_id=1)
    _add_relevanz_coding(db, pv, segment_id=2, value="0")

    path = export_long(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")

    assert RELEVANZ_VARIABLE not in set(df["variable"])
    # Regression: the 8 real codings are unchanged; the 2 _relevanz rows dropped.
    assert len(df) == 8
    assert set(df["variable"]) == {"haltung", "fokus"}
    db.close()


def test_export_wide_konsens_is_llm_only(tmp_path):
    """F04/F26: a human vote on a real variable must not move konsens__<var>.

    konsens__<var> is computed over the LLM coders only (mirroring the time
    series / aggregate._consensus_per_segment); a human countersample coding
    renders as its own per-coder column but never enters the consensus.
    """
    from kodiak import aggregate

    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    human = db.get_or_create_coder(type="human", name="anna")
    run_h = db.create_run(coder_id=human, prompt_version_id=pv)

    def hcode(seg, variable, value):
        db.insert_coding(
            segment_id=seg, coder_id=human, run_id=run_h, prompt_version_id=pv,
            variable=variable, value=value, quotes=[], rationale=None,
            raw_response="", valid=True, error=None,
        )

    # seg2 LLMs: haltung 0/2 -> LLM-only median "1". A human 2 would push a
    # contaminated median to "2".
    hcode(2, "haltung", "2")
    # seg1 LLMs: fokus produktivitaet/soziales (tie). A human "soziales" would
    # break the tie to a unique consensus if it leaked in.
    hcode(1, "fokus", "soziales")

    path = export_wide(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")

    row2 = df[df["segment_id"] == "2"].iloc[0]
    assert row2["konsens__haltung"] == "1"  # LLM-only median, not the human's 2
    row1 = df[df["segment_id"] == "1"].iloc[0]
    assert row1["konsens_eindeutig__fokus"] == "False"  # human vote did not break the tie

    # Matches the time-series consensus population exactly.
    cons = aggregate._consensus_per_segment(db, codebuch, prompt_version_id=pv)
    assert cons.get((2, "haltung")) == "1"
    assert (1, "fokus") not in cons  # ambiguous -> dropped in both

    # The human per-coder columns still render with the human's own values.
    assert "anna__haltung" in df.columns
    assert row2["anna__haltung"] == "2"
    db.close()


def test_export_wide_excludes_relevanz(tmp_path):
    db, codebuch, pv = _build_db(tmp_path, with_dates=True)
    _add_relevanz_coding(db, pv, segment_id=1)

    path = export_wide(db, codebuch, prompt_version_id=pv, out_dir=tmp_path / "e")
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")

    # No column mentions the reserved variable...
    assert not any(RELEVANZ_VARIABLE in col for col in df.columns)
    # ...and a human relevance-only coder never spawns per-coder columns.
    assert not any(col.startswith("human-rel__") for col in df.columns)
    # Regression: consensus columns + segment count unchanged.
    assert len(df) == 2
    assert df[df["segment_id"] == "1"].iloc[0]["konsens__haltung"] == "2"
    db.close()
