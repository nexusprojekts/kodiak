"""Tests for kodiak.db — schema, dedup, idempotency, resume mechanism."""

from __future__ import annotations

import sqlite3
import types

import pytest

from kodiak.db import SCHEMA_SQL, Database, DatenbankFehler
from kodiak.i18n import t


def _seg(position: int, char_start: int, char_end: int, text: str):
    """Duck-typed Segment (avoid importing kodiak.segmenter)."""
    return types.SimpleNamespace(
        position=position, char_start=char_start, char_end=char_end, text=text
    )


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "projekt.db")
    database.init_schema()
    yield database
    database.close()


def _prepare_pv(db: Database) -> int:
    return db.get_or_create_prompt_version(
        hash="h1", template_text="TPL", codebook_yaml="yaml: 1"
    )


# ---------------------------------------------------------------- schema ----
def test_schema_tables_and_columns(db):
    conn = db._conn
    tables = {
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    for expected in (
        "documents",
        "segments",
        "coders",
        "prompt_versions",
        "runs",
        "codings",
    ):
        assert expected in tables

    cols = {r["name"] for r in conn.execute("PRAGMA table_info(codings)").fetchall()}
    for expected in (
        "segment_id",
        "coder_id",
        "run_id",
        "prompt_version_id",
        "variable",
        "value",
        "quotes_json",
        "rationale",
        "raw_response",
        "valid",
        "error",
        "repeat_index",
        "created_at",
    ):
        assert expected in cols

    doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
    assert {"source_id", "title", "date", "meta_json", "text", "created_at"} <= doc_cols

    seg_cols = {r["name"] for r in conn.execute("PRAGMA table_info(segments)").fetchall()}
    assert {"document_id", "position", "char_start", "char_end", "relevant"} <= seg_cols


def test_codings_unique_index_exists(db):
    conn = db._conn
    index_lists = conn.execute("PRAGMA index_list(codings)").fetchall()
    assert any(row["unique"] for row in index_lists), "no UNIQUE index on codings"

    # the unique index must cover exactly the five resume-key columns
    unique_cols = None
    for row in index_lists:
        if row["unique"]:
            info = conn.execute(f"PRAGMA index_info({row['name']})").fetchall()
            unique_cols = [i["name"] for i in info]
            break
    assert unique_cols == [
        "segment_id",
        "coder_id",
        "variable",
        "prompt_version_id",
        "repeat_index",
    ]


def test_pragmas_enabled(db):
    conn = db._conn
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


# ------------------------------------------------------------- documents ----
def test_insert_document_dedup(db):
    id1 = db.insert_document(
        source_id="a", title="T", date="2024-01-10", text="Hallo Welt",
        meta={"quelle": "forum"},
    )
    id2 = db.insert_document(
        source_id="a", title="Other", date=None, text="anders", meta={},
    )
    assert id1 == id2
    assert db.count_documents() == 1
    row = db.get_document(id1)
    # original row preserved (INSERT OR IGNORE keeps first)
    assert row["title"] == "T"
    assert row["date"] == "2024-01-10"


def test_document_date_none_survives(db):
    doc_id = db.insert_document(
        source_id="nodate", title=None, date=None, text="x", meta={}
    )
    assert db.get_document(doc_id)["date"] is None


def test_get_document_missing_raises(db):
    with pytest.raises(DatenbankFehler):
        db.get_document(999)


def test_iter_documents_order(db):
    db.insert_document(source_id="a", title=None, date=None, text="1", meta={})
    db.insert_document(source_id="b", title=None, date=None, text="2", meta={})
    ids = [r["source_id"] for r in db.iter_documents()]
    assert ids == ["a", "b"]


# -------------------------------------------------------------- segments ----
def test_insert_segments_returns_ordered_ids(db):
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcdef", meta={})
    segs = [_seg(0, 0, 3, "abc"), _seg(1, 3, 6, "def")]
    ids = db.insert_segments(doc, segs)
    assert len(ids) == 2
    assert ids[0] < ids[1]
    assert db.count_segments() == 2
    first = db.get_segment(ids[0])
    assert first["position"] == 0
    assert first["char_start"] == 0 and first["char_end"] == 3
    assert first["text"] == "abc"
    assert first["relevant"] is None


def test_iter_segments_with_document_join(db):
    doc = db.insert_document(
        source_id="s1", title="Titel", date="2024-05-01", text="hallo", meta={}
    )
    db.insert_segments(doc, [_seg(0, 0, 5, "hallo")])
    rows = list(db.iter_segments_with_document())
    assert len(rows) == 1
    r = rows[0]
    assert r["source_id"] == "s1"
    assert r["title"] == "Titel"
    assert r["date"] == "2024-05-01"
    assert r["text"] == "hallo"


def test_iter_segments_only_relevant(db):
    doc = db.insert_document(source_id="s", title=None, date=None, text="ab", meta={})
    db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    # nothing marked relevant yet -> only_relevant excludes NULL
    assert list(db.iter_segments(only_relevant=True)) == []
    assert len(list(db.iter_segments(only_relevant=False))) == 1


def test_get_segment_missing_raises(db):
    with pytest.raises(DatenbankFehler):
        db.get_segment(12345)


# ---------------------------------------------------------------- coders ----
def test_get_or_create_coder_idempotent(db):
    a = db.get_or_create_coder(type="llm", name="mock-a", provider="mock", model=None)
    b = db.get_or_create_coder(type="llm", name="mock-a", provider="mock", model="ignored")
    assert a == b
    # identity is (type, name): same name different type -> new coder
    c = db.get_or_create_coder(type="human", name="mock-a")
    assert c != a
    row = db.get_coder(a)
    assert row["type"] == "llm"
    assert row["active"] == 1


def test_coder_params_roundtrip(db):
    cid = db.get_or_create_coder(
        type="llm", name="p", params={"temperature": 0.0, "ä": "ö"}
    )
    row = db.get_coder(cid)
    import json

    assert json.loads(row["params_json"]) == {"temperature": 0.0, "ä": "ö"}


def test_list_coders_filters(db):
    db.get_or_create_coder(type="llm", name="l1", active=True)
    db.get_or_create_coder(type="llm", name="l2", active=False)
    db.get_or_create_coder(type="human", name="h1")
    assert len(db.list_coders()) == 3
    assert {r["name"] for r in db.list_coders(type="llm")} == {"l1", "l2"}
    assert {r["name"] for r in db.list_coders(active=True)} == {"l1", "h1"}
    assert {r["name"] for r in db.list_coders(type="llm", active=False)} == {"l2"}


def test_get_coder_missing_raises(db):
    with pytest.raises(DatenbankFehler):
        db.get_coder(42)


def test_get_or_create_coder_refreshes_metadata(db):
    # F7: reusing an existing (type, name) with new non-None metadata updates it.
    cid = db.get_or_create_coder(
        type="llm", name="c1", provider="mock", model="mock-model",
        params={"temperature": 0.0}, active=True,
    )
    row = db.get_coder(cid)
    assert row["provider"] == "mock"
    assert row["active"] == 1

    same = db.get_or_create_coder(
        type="llm", name="c1", provider="openai", model="gpt-x",
        params={"temperature": 0.7}, active=False,
    )
    assert same == cid  # identity (type, name) preserved, id never changes
    import json

    row = db.get_coder(cid)
    assert row["provider"] == "openai"
    assert row["model"] == "gpt-x"
    assert json.loads(row["params_json"]) == {"temperature": 0.7}
    assert row["active"] == 0


def test_get_or_create_coder_none_values_leave_fields_untouched(db):
    # F7: passing None for a field must not overwrite/blank the stored value.
    cid = db.get_or_create_coder(
        type="llm", name="c2", provider="openai", model="gpt-x",
        params={"a": 1}, active=False,
    )
    same = db.get_or_create_coder(type="llm", name="c2")  # all metadata None
    assert same == cid
    import json

    row = db.get_coder(cid)
    assert row["provider"] == "openai"
    assert row["model"] == "gpt-x"
    assert json.loads(row["params_json"]) == {"a": 1}
    assert row["active"] == 0  # active=None left the stored 0 intact

    # partial refresh: only provider supplied, the rest untouched
    db.get_or_create_coder(type="llm", name="c2", provider="ollama")
    row = db.get_coder(cid)
    assert row["provider"] == "ollama"
    assert row["model"] == "gpt-x"
    assert json.loads(row["params_json"]) == {"a": 1}
    assert row["active"] == 0


# ------------------------------------------------------- prompt versions ----
def test_get_or_create_prompt_version_idempotent(db):
    a = db.get_or_create_prompt_version(hash="h", template_text="T", codebook_yaml="Y")
    b = db.get_or_create_prompt_version(hash="h", template_text="T2", codebook_yaml="Y2")
    assert a == b
    assert db.latest_prompt_version_id() == a


def test_latest_prompt_version_none_when_empty(db):
    assert db.latest_prompt_version_id() is None


def test_latest_prompt_version_picks_max(db):
    a = db.get_or_create_prompt_version(hash="h1", template_text="T", codebook_yaml="Y")
    b = db.get_or_create_prompt_version(hash="h2", template_text="T", codebook_yaml="Y2")
    assert db.latest_prompt_version_id() == max(a, b)


# ------------------------------------------------------------------ runs ----
def test_create_and_finish_run(db):
    pv = _prepare_pv(db)
    coder = db.get_or_create_coder(type="llm", name="m")
    run_id = db.create_run(coder_id=coder, prompt_version_id=pv)
    row = db._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "running"
    assert row["started_at"] is not None
    assert row["finished_at"] is None

    db.finish_run(run_id, status="ok", stats={"n_ok": 5, "n_invalid": 0})
    row = db._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "ok"
    assert row["finished_at"] is not None
    import json

    assert json.loads(row["stats_json"])["n_ok"] == 5


# --------------------------------------------------------------- codings ----
def _insert(db, seg, coder, pv, run, variable, *, value="0", repeat_index=0, valid=True):
    return db.insert_coding(
        segment_id=seg,
        coder_id=coder,
        run_id=run,
        prompt_version_id=pv,
        variable=variable,
        value=value,
        quotes=["Beleg"],
        rationale="weil",
        raw_response="{}",
        valid=valid,
        error=None,
        repeat_index=repeat_index,
    )


def test_insert_coding_or_ignore(db):
    pv = _prepare_pv(db)
    coder = db.get_or_create_coder(type="llm", name="m")
    run = db.create_run(coder_id=coder, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="ab", meta={})
    (seg,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])

    assert _insert(db, seg, coder, pv, run, "haltung") is True
    # identical key -> UNIQUE conflict, no dup
    assert _insert(db, seg, coder, pv, run, "haltung") is False
    # different repeat_index -> new row
    assert _insert(db, seg, coder, pv, run, "haltung", repeat_index=1) is True
    # different variable -> new row
    assert _insert(db, seg, coder, pv, run, "fokus") is True

    rows = list(db.iter_codings(prompt_version_id=pv))
    assert len(rows) == 3


def test_insert_coding_quotes_json_utf8(db):
    pv = _prepare_pv(db)
    coder = db.get_or_create_coder(type="llm", name="m")
    run = db.create_run(coder_id=coder, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="Bürofläche", meta={})
    (seg,) = db.insert_segments(doc, [_seg(0, 0, 10, "Bürofläche")])
    db.insert_coding(
        segment_id=seg, coder_id=coder, run_id=run, prompt_version_id=pv,
        variable="v", value="0", quotes=["Bürofläche"], rationale=None,
        raw_response=None, valid=True, error=None,
    )
    row = next(db.iter_codings(prompt_version_id=pv))
    import json

    assert json.loads(row["quotes_json"]) == ["Bürofläche"]


def test_delete_coding_removes_exactly_one_key(db):
    # F-NEW: explicit replace path for human-coder corrections.
    pv = _prepare_pv(db)
    coder = db.get_or_create_coder(type="human", name="mensch")
    run = db.create_run(coder_id=coder, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="ab", meta={})
    (seg,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])

    _insert(db, seg, coder, pv, run, "haltung", value="0")
    _insert(db, seg, coder, pv, run, "haltung", value="1", repeat_index=1)
    _insert(db, seg, coder, pv, run, "fokus", value="0")
    assert len(list(db.iter_codings(prompt_version_id=pv))) == 3

    # delete exactly one UNIQUE key; the other rows stay
    deleted = db.delete_coding(
        segment_id=seg, coder_id=coder, variable="haltung",
        prompt_version_id=pv, repeat_index=0,
    )
    assert deleted is True
    remaining = {(r["variable"], r["repeat_index"]) for r in db.iter_codings(prompt_version_id=pv)}
    assert remaining == {("haltung", 1), ("fokus", 0)}

    # deleting an absent key returns False and changes nothing
    assert (
        db.delete_coding(
            segment_id=seg, coder_id=coder, variable="haltung",
            prompt_version_id=pv, repeat_index=0,
        )
        is False
    )
    assert len(list(db.iter_codings(prompt_version_id=pv))) == 2

    # after delete, the same key can be re-inserted (INSERT OR IGNORE succeeds)
    assert _insert(db, seg, coder, pv, run, "haltung", value="5") is True
    row = next(
        r for r in db.iter_codings(prompt_version_id=pv)
        if r["variable"] == "haltung" and r["repeat_index"] == 0
    )
    assert row["value"] == "5"


def test_iter_codings_valid_filter(db):
    pv = _prepare_pv(db)
    coder = db.get_or_create_coder(type="llm", name="m")
    run = db.create_run(coder_id=coder, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="ab", meta={})
    (seg,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    _insert(db, seg, coder, pv, run, "v1", valid=True)
    _insert(db, seg, coder, pv, run, "v2", valid=False)
    assert len(list(db.iter_codings(prompt_version_id=pv, valid=True))) == 1
    assert len(list(db.iter_codings(prompt_version_id=pv, valid=False))) == 1
    assert len(list(db.iter_codings(prompt_version_id=pv))) == 2


def test_existing_coding_keys(db):
    pv = _prepare_pv(db)
    coder = db.get_or_create_coder(type="llm", name="m")
    run = db.create_run(coder_id=coder, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="ab", meta={})
    (s1,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    (s2,) = db.insert_segments(doc, [_seg(1, 0, 2, "cd")])
    _insert(db, s1, coder, pv, run, "haltung")
    _insert(db, s1, coder, pv, run, "fokus", repeat_index=1)
    _insert(db, s2, coder, pv, run, "haltung")

    keys = db.existing_coding_keys(pv)
    assert keys == {
        (s1, coder, "haltung", 0),
        (s1, coder, "fokus", 1),
        (s2, coder, "haltung", 0),
    }
    # different pv is isolated
    pv2 = db.get_or_create_prompt_version(hash="hX", template_text="T", codebook_yaml="Y")
    assert db.existing_coding_keys(pv2) == set()


def test_codings_for_reliability(db):
    pv = _prepare_pv(db)
    llm = db.get_or_create_coder(type="llm", name="m")
    human = db.get_or_create_coder(type="human", name="mensch")
    run = db.create_run(coder_id=llm, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="ab", meta={})
    (s1,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    (s2,) = db.insert_segments(doc, [_seg(1, 0, 2, "cd")])
    _insert(db, s1, llm, pv, run, "haltung", value="0")
    _insert(db, s2, llm, pv, run, "haltung", value="1")
    _insert(db, s1, human, pv, run, "haltung", value="0")
    # invalid + repeat_index!=0 excluded
    _insert(db, s1, llm, pv, run, "haltung", value="9", valid=False)
    _insert(db, s1, llm, pv, run, "haltung", value="1", repeat_index=1)

    all_rows = db.codings_for_reliability(prompt_version_id=pv, variable="haltung")
    assert len(all_rows) == 3  # 2 llm valid r0 + 1 human valid r0
    assert all("coder_type" in r.keys() for r in all_rows)

    llm_only = db.codings_for_reliability(
        prompt_version_id=pv, variable="haltung", coder_types=["llm"]
    )
    assert len(llm_only) == 2
    assert all(r["coder_type"] == "llm" for r in llm_only)

    restricted = db.codings_for_reliability(
        prompt_version_id=pv, variable="haltung", segment_ids={s1}
    )
    assert {int(r["segment_id"]) for r in restricted} == {s1}


# ------------------------------------------------ M2 dashboard read helpers ---
def test_count_codings_filters(db):
    pv = _prepare_pv(db)
    pv2 = db.get_or_create_prompt_version(
        hash="h2", template_text="T", codebook_yaml="Y"
    )
    coder = db.get_or_create_coder(type="llm", name="m")
    run = db.create_run(coder_id=coder, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="ab", meta={})
    (seg,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    _insert(db, seg, coder, pv, run, "v1", valid=True)
    _insert(db, seg, coder, pv, run, "v2", valid=False)
    _insert(db, seg, coder, pv, run, "v3", valid=True)
    _insert(db, seg, coder, pv2, run, "v1", valid=True)  # different pv

    assert db.count_codings() == 4
    assert db.count_codings(prompt_version_id=pv) == 3
    assert db.count_codings(prompt_version_id=pv, valid=True) == 2
    assert db.count_codings(prompt_version_id=pv, valid=False) == 1
    assert db.count_codings(valid=True) == 3
    assert db.count_codings(prompt_version_id=pv2) == 1
    # empty db (fresh pv with no codings) -> 0, never raises
    pv3 = db.get_or_create_prompt_version(hash="h3", template_text="T", codebook_yaml="Y")
    assert db.count_codings(prompt_version_id=pv3) == 0


def test_list_runs_join_and_ordering(db):
    pv = _prepare_pv(db)
    c1 = db.get_or_create_coder(type="llm", name="alpha", provider="mock", model="m")
    c2 = db.get_or_create_coder(type="human", name="mensch")
    r1 = db.create_run(coder_id=c1, prompt_version_id=pv)
    r2 = db.create_run(coder_id=c2, prompt_version_id=pv)
    r3 = db.create_run(coder_id=c1, prompt_version_id=pv)

    runs = db.list_runs()
    # newest first (ORDER BY runs.id DESC)
    assert [r["id"] for r in runs] == [r3, r2, r1]
    # join columns present + full runs.* row
    top = runs[0]
    assert top["coder_name"] == "alpha"
    assert top["coder_type"] == "llm"
    assert top["status"] == "running"
    assert top["prompt_version_id"] == pv
    assert top["started_at"] is not None

    # the human run carries its own coder metadata
    human_run = next(r for r in runs if r["id"] == r2)
    assert human_run["coder_name"] == "mensch"
    assert human_run["coder_type"] == "human"

    # limit returns only the newest N
    assert [r["id"] for r in db.list_runs(limit=2)] == [r3, r2]
    assert db.list_runs(limit=0) == []


def test_coding_stats_by_coder_aggregation(db):
    pv = _prepare_pv(db)
    pv2 = db.get_or_create_prompt_version(
        hash="h2", template_text="T", codebook_yaml="Y"
    )
    llm = db.get_or_create_coder(type="llm", name="zeta", provider="mock", model="m")
    human = db.get_or_create_coder(type="human", name="anna")
    db.get_or_create_coder(type="llm", name="idle")  # never codes anything
    run = db.create_run(coder_id=llm, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcd", meta={})
    (s1,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    (s2,) = db.insert_segments(doc, [_seg(1, 2, 4, "cd")])

    # zeta (llm): 2 valid + 1 invalid on pv
    _insert(db, s1, llm, pv, run, "v1", valid=True)
    _insert(db, s2, llm, pv, run, "v1", valid=True)
    _insert(db, s1, llm, pv, run, "v2", valid=False)
    # anna (human): 1 valid on pv
    _insert(db, s1, human, pv, run, "v1", valid=True)
    # zeta on a different pv (excluded when filtering to pv)
    _insert(db, s1, llm, pv2, run, "v1", valid=True)

    stats = db.coding_stats_by_coder(prompt_version_id=pv)
    # ORDER BY name -> anna, zeta; idle has no codings so it is absent
    assert [r["name"] for r in stats] == ["anna", "zeta"]
    by_name = {r["name"]: r for r in stats}
    assert by_name["zeta"]["coder_id"] == llm
    assert by_name["zeta"]["type"] == "llm"
    assert by_name["zeta"]["n_valid"] == 2
    assert by_name["zeta"]["n_invalid"] == 1
    assert by_name["anna"]["type"] == "human"
    assert by_name["anna"]["n_valid"] == 1
    assert by_name["anna"]["n_invalid"] == 0

    # without the pv filter, zeta's pv2 coding is counted too
    all_stats = {r["name"]: r for r in db.coding_stats_by_coder()}
    assert all_stats["zeta"]["n_valid"] == 3
    assert "idle" not in all_stats  # coders without codings never appear


def test_row_factory_is_row(db):
    db.insert_document(source_id="d", title=None, date=None, text="x", meta={})
    row = next(db.iter_documents())
    assert isinstance(row, sqlite3.Row)


# ------------------------------------------------------------- M3 notizen ----
def _seg_and_coder(db, *, ctype="human", cname="mensch"):
    """A real segment + coder id pair (notizen have FKs to both)."""
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcdef", meta={})
    (seg,) = db.insert_segments(doc, [_seg(0, 0, 6, "abcdef")])
    coder = db.get_or_create_coder(type=ctype, name=cname)
    return seg, coder


def test_add_and_list_notizen_filters_and_order(db):
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcdef", meta={})
    s1, s2 = db.insert_segments(doc, [_seg(0, 0, 3, "abc"), _seg(1, 3, 6, "def")])
    c1 = db.get_or_create_coder(type="human", name="a")
    c2 = db.get_or_create_coder(type="human", name="b")

    n1 = db.add_notiz(segment_id=s1, coder_id=c1, typ="unsicher")
    n2 = db.add_notiz(segment_id=s1, coder_id=c1, typ="fund", text="siehe X")
    n3 = db.add_notiz(segment_id=s2, coder_id=c2, typ="fund")
    assert n1 < n2 < n3

    # no filter -> newest first (ORDER BY id DESC)
    assert [r["id"] for r in db.list_notizen()] == [n3, n2, n1]
    # each filter narrows correctly
    assert {r["id"] for r in db.list_notizen(segment_id=s1)} == {n1, n2}
    assert {r["id"] for r in db.list_notizen(coder_id=c2)} == {n3}
    assert {r["id"] for r in db.list_notizen(typ="fund")} == {n2, n3}
    # AND-combined filters
    assert [r["id"] for r in db.list_notizen(segment_id=s1, typ="fund")] == [n2]
    # default text is empty, supplied text is stored
    assert db.list_notizen(typ="unsicher")[0]["text"] == ""
    assert db.list_notizen(segment_id=s1, typ="fund")[0]["text"] == "siehe X"


def test_delete_notiz_true_then_false(db):
    seg, coder = _seg_and_coder(db)
    nid = db.add_notiz(segment_id=seg, coder_id=coder, typ="unsicher")
    assert db.delete_notiz(nid) is True
    assert db.list_notizen() == []
    # deleting again / an unknown id -> False, nothing changes
    assert db.delete_notiz(nid) is False
    assert db.delete_notiz(999999) is False


def test_add_notiz_invalid_typ_raises_localized(db):
    seg, coder = _seg_and_coder(db)
    with pytest.raises(DatenbankFehler) as ei:
        db.add_notiz(segment_id=seg, coder_id=coder, typ="bogus")
    # compare against the catalog function, never a literal (key added in parallel)
    assert str(ei.value) == t("error.db.notiz_typ", typ="bogus")
    # the invalid insert never reached the table
    assert db.list_notizen() == []


def test_notizen_migration_on_pre_m3_db(tmp_path):
    # Build a DB file with the PRE-M3 schema (six tables, no notizen).
    path = tmp_path / "projekt.db"
    old_ddl = SCHEMA_SQL.split("CREATE TABLE IF NOT EXISTS notizen")[0]
    raw = sqlite3.connect(str(path))
    raw.executescript(old_ddl)
    raw.commit()
    tables = {
        r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert "codings" in tables and "notizen" not in tables
    raw.close()

    # Opening + init_schema() must add notizen additively (CREATE TABLE IF NOT EXISTS).
    db = Database(path)
    db.init_schema()
    doc = db.insert_document(source_id="d", title=None, date=None, text="ab", meta={})
    (seg,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    coder = db.get_or_create_coder(type="human", name="m")
    nid = db.add_notiz(segment_id=seg, coder_id=coder, typ="fund", text="x")
    assert nid > 0
    assert [r["id"] for r in db.list_notizen(segment_id=seg)] == [nid]
    db.close()


# ------------------------------------------------- M3 review read/write help ---
def test_update_rationale_only_matching_rows_returns_count(db):
    pv = _prepare_pv(db)
    pv2 = db.get_or_create_prompt_version(hash="h2", template_text="T", codebook_yaml="Y")
    a = db.get_or_create_coder(type="human", name="a")
    b = db.get_or_create_coder(type="human", name="b")
    run = db.create_run(coder_id=a, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcd", meta={})
    (s1,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    (s2,) = db.insert_segments(doc, [_seg(1, 2, 4, "cd")])

    # matching: coder a, s1, pv, repeat_index=0 -> two variables
    _insert(db, s1, a, pv, run, "haltung")
    _insert(db, s1, a, pv, run, "fokus")
    # non-matching rows
    _insert(db, s1, a, pv, run, "haltung", repeat_index=1)  # repeat != 0
    _insert(db, s1, b, pv, run, "haltung")                  # other coder
    _insert(db, s2, a, pv, run, "haltung")                  # other segment
    _insert(db, s1, a, pv2, run, "haltung")                 # other pv

    n = db.update_rationale(
        segment_id=s1, coder_id=a, prompt_version_id=pv, rationale="Kommentar"
    )
    assert n == 2

    def rationale(seg, coder, pv_, var, repeat=0):
        row = next(
            r
            for r in db.iter_codings(prompt_version_id=pv_)
            if int(r["segment_id"]) == seg
            and int(r["coder_id"]) == coder
            and r["variable"] == var
            and int(r["repeat_index"]) == repeat
        )
        return row["rationale"]

    assert rationale(s1, a, pv, "haltung") == "Kommentar"
    assert rationale(s1, a, pv, "fokus") == "Kommentar"
    # every non-matching row keeps the _insert default "weil"
    assert rationale(s1, a, pv, "haltung", repeat=1) == "weil"
    assert rationale(s1, b, pv, "haltung") == "weil"
    assert rationale(s2, a, pv, "haltung") == "weil"
    assert rationale(s1, a, pv2, "haltung") == "weil"

    # rationale can be cleared to NULL; still returns the matched-row count
    assert (
        db.update_rationale(
            segment_id=s1, coder_id=a, prompt_version_id=pv, rationale=None
        )
        == 2
    )
    assert rationale(s1, a, pv, "haltung") is None


def test_codings_by_coder_validity_and_order(db):
    pv = _prepare_pv(db)
    a = db.get_or_create_coder(type="human", name="a")
    b = db.get_or_create_coder(type="llm", name="b")
    run = db.create_run(coder_id=a, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcd", meta={})
    (s1,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    (s2,) = db.insert_segments(doc, [_seg(1, 2, 4, "cd")])

    # coder a: valid + invalid + a repeat_index=1 row (excluded)
    _insert(db, s1, a, pv, run, "haltung", valid=True)
    _insert(db, s1, a, pv, run, "fokus", valid=False)
    _insert(db, s2, a, pv, run, "haltung", valid=True)
    _insert(db, s1, a, pv, run, "haltung", repeat_index=1)  # excluded
    # coder b: excluded (different coder)
    _insert(db, s1, b, pv, run, "haltung", valid=True)

    rows = db.codings_by_coder(coder_id=a, prompt_version_id=pv)
    # only a's repeat_index=0 rows, valid AND invalid, ordered by id (insertion order)
    assert [
        (int(r["segment_id"]), r["variable"], int(r["valid"])) for r in rows
    ] == [(s1, "haltung", 1), (s1, "fokus", 0), (s2, "haltung", 1)]
    # plain codings columns are present
    assert {
        "segment_id",
        "coder_id",
        "variable",
        "value",
        "valid",
        "repeat_index",
    } <= set(rows[0].keys())


def test_codings_for_document_join_columns_and_order(db):
    pv = _prepare_pv(db)
    llm = db.get_or_create_coder(type="llm", name="zeta")
    human = db.get_or_create_coder(type="human", name="anna")
    run = db.create_run(coder_id=llm, prompt_version_id=pv)
    doc1 = db.insert_document(
        source_id="doc1", title="D1", date=None, text="abcdef", meta={}
    )
    s1, s2 = db.insert_segments(doc1, [_seg(0, 0, 3, "abc"), _seg(1, 3, 6, "def")])
    doc2 = db.insert_document(source_id="doc2", title="D2", date=None, text="gh", meta={})
    (s3,) = db.insert_segments(doc2, [_seg(0, 0, 2, "gh")])

    # doc1 codings (both coders, valid + invalid, plus a repeat row)
    _insert(db, s2, llm, pv, run, "haltung", valid=True)     # position 1
    _insert(db, s1, human, pv, run, "haltung", valid=True)   # position 0, anna
    _insert(db, s1, llm, pv, run, "haltung", valid=False)    # position 0, zeta, invalid
    _insert(db, s1, llm, pv, run, "fokus", valid=True)       # position 0, zeta
    _insert(db, s1, llm, pv, run, "haltung", repeat_index=1)  # excluded (repeat)
    # doc2 coding excluded (other document)
    _insert(db, s3, llm, pv, run, "haltung", valid=True)

    rows = db.codings_for_document(document_id=doc1, prompt_version_id=pv)
    # ORDER BY position, coder_name, variable ; valid AND invalid included
    assert [
        (int(r["position"]), r["coder_name"], r["variable"], int(r["valid"]))
        for r in rows
    ] == [
        (0, "anna", "haltung", 1),
        (0, "zeta", "fokus", 1),
        (0, "zeta", "haltung", 0),
        (1, "zeta", "haltung", 1),
    ]
    # joined columns present alongside the codings columns
    assert {
        "segment_text",
        "coder_name",
        "coder_type",
        "position",
        "char_start",
        "char_end",
        "segment_id",
        "coder_id",
        "variable",
        "value",
        "valid",
    } <= set(rows[0].keys())
    anna_row = rows[0]
    assert anna_row["coder_type"] == "human"
    assert anna_row["segment_text"] == "abc"
    assert anna_row["char_start"] == 0 and anna_row["char_end"] == 3


# ---------------------------------------------------- M4 relevance helpers ----
def _three_segments(db):
    doc = db.insert_document(source_id="d", title="T", date="2024-01-01", text="abcdef", meta={})
    return db.insert_segments(
        doc, [_seg(0, 0, 2, "ab"), _seg(1, 2, 4, "cd"), _seg(2, 4, 6, "ef")]
    )


def test_set_and_reset_relevance_roundtrip(db):
    s1, s2, s3 = _three_segments(db)
    db.set_relevance(segment_id=s1, relevant=True, source="schlagwort")
    db.set_relevance(segment_id=s2, relevant=False, source="llm")
    r1, r2, r3 = db.get_segment(s1), db.get_segment(s2), db.get_segment(s3)
    assert r1["relevant"] == 1 and r1["relevance_source"] == "schlagwort"
    assert r2["relevant"] == 0 and r2["relevance_source"] == "llm"
    assert r3["relevant"] is None and r3["relevance_source"] is None

    # reset clears all rows and returns the affected rowcount
    affected = db.reset_relevance()
    assert affected == 3
    for s in (s1, s2, s3):
        row = db.get_segment(s)
        assert row["relevant"] is None and row["relevance_source"] is None


def test_set_relevance_overwrites_previous_verdict(db):
    s1, _s2, _s3 = _three_segments(db)
    db.set_relevance(segment_id=s1, relevant=False, source="schlagwort")
    db.set_relevance(segment_id=s1, relevant=True, source="llm")
    row = db.get_segment(s1)
    assert row["relevant"] == 1 and row["relevance_source"] == "llm"


def test_count_segments_by_relevance_buckets(db):
    s1, s2, s3 = _three_segments(db)
    db.set_relevance(segment_id=s1, relevant=True, source="llm")
    db.set_relevance(segment_id=s2, relevant=False, source="llm")
    # s3 stays open (relevant IS NULL)
    assert db.count_segments_by_relevance() == {
        "relevant": 1,
        "irrelevant": 1,
        "offen": 1,
    }


def test_count_segments_by_relevance_empty(db):
    assert db.count_segments_by_relevance() == {
        "relevant": 0,
        "irrelevant": 0,
        "offen": 0,
    }


def test_iter_segments_with_document_relevanz_filter(db):
    s1, s2, s3 = _three_segments(db)
    db.set_relevance(segment_id=s1, relevant=True, source="llm")
    db.set_relevance(segment_id=s2, relevant=False, source="llm")
    # s3 open

    assert [r["id"] for r in db.iter_segments_with_document(relevanz="relevant")] == [s1]
    assert [r["id"] for r in db.iter_segments_with_document(relevanz="irrelevant")] == [s2]
    assert [r["id"] for r in db.iter_segments_with_document(relevanz="offen")] == [s3]
    # the document join columns are still present with the relevanz filter
    row = next(iter(db.iter_segments_with_document(relevanz="relevant")))
    assert row["source_id"] == "d" and row["title"] == "T"


def test_iter_segments_with_document_only_relevant_unchanged(db):
    s1, _s2, _s3 = _three_segments(db)
    db.set_relevance(segment_id=s1, relevant=True, source="llm")
    # backward compat: only_relevant keeps relevant=1, excludes 0 and NULL
    assert [r["id"] for r in db.iter_segments_with_document(only_relevant=True)] == [s1]
    # default (no filter) returns every segment
    assert len(list(db.iter_segments_with_document())) == 3


def test_iter_segments_with_document_conflicting_params_raises(db):
    _three_segments(db)
    with pytest.raises(ValueError):
        list(db.iter_segments_with_document(only_relevant=True, relevanz="relevant"))


def test_iter_segments_with_document_bad_relevanz_raises(db):
    _three_segments(db)
    with pytest.raises(ValueError):
        list(db.iter_segments_with_document(relevanz="bogus"))


# ------------------------------------------------ M4 list_prompt_versions ----
def test_list_prompt_versions_ordering_and_counts(db):
    pv1 = db.get_or_create_prompt_version(hash="h1", template_text="T", codebook_yaml="Y")
    pv2 = db.get_or_create_prompt_version(hash="h2", template_text="T", codebook_yaml="Y2")
    pv3 = db.get_or_create_prompt_version(hash="h3", template_text="T", codebook_yaml="Y3")
    coder = db.get_or_create_coder(type="llm", name="m")
    run = db.create_run(coder_id=coder, prompt_version_id=pv1)
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcd", meta={})
    s1, s2 = db.insert_segments(doc, [_seg(0, 0, 2, "ab"), _seg(1, 2, 4, "cd")])
    _insert(db, s1, coder, pv1, run, "v1")
    _insert(db, s2, coder, pv1, run, "v1")
    _insert(db, s1, coder, pv2, run, "v1")
    # pv3 is never coded -> n_codings must be 0 (LEFT JOIN)

    rows = db.list_prompt_versions()
    assert [r["id"] for r in rows] == [pv1, pv2, pv3]  # ascending by id
    by_id = {r["id"]: r for r in rows}
    assert by_id[pv1]["n_codings"] == 2
    assert by_id[pv2]["n_codings"] == 1
    assert by_id[pv3]["n_codings"] == 0
    assert by_id[pv1]["hash"] == "h1"
    assert by_id[pv1]["created_at"] is not None


def test_list_prompt_versions_empty(db):
    assert db.list_prompt_versions() == []


# ------------------------------------------------ M4 document_created_span ----
def test_document_created_span_empty_and_filled(db):
    assert db.document_created_span() == (None, None)
    db.insert_document(source_id="a", title=None, date=None, text="x", meta={})
    db.insert_document(source_id="b", title=None, date=None, text="y", meta={})
    von, bis = db.document_created_span()
    assert von is not None and bis is not None
    assert von <= bis
