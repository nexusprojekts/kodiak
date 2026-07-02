"""Tests for kodiak.db — schema, dedup, idempotency, resume mechanism."""

from __future__ import annotations

import sqlite3
import types

import pytest

from kodiak.db import Database, DatenbankFehler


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


def test_row_factory_is_row(db):
    db.insert_document(source_id="d", title=None, date=None, text="x", meta={})
    row = next(db.iter_documents())
    assert isinstance(row, sqlite3.Row)
