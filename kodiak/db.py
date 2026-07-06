"""SQLite schema + thread-safe data access layer.

The UNIQUE constraint on ``codings`` (segment_id, coder_id, variable,
prompt_version_id, repeat_index) is the resume mechanism: already-coded
combinations are skipped via ``INSERT OR IGNORE`` so interrupted runs resume
for free. Never weaken this constraint (see CLAUDE.md / PROJEKTPLAN §5).

One shared connection is used across the coding ThreadPool workers
(``check_same_thread=False``); every write is serialized through a single
``threading.Lock`` and committed immediately. Reads happen on the main thread
(worklist build, export, reliability); workers only ever call
``insert_coding``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from kodiak.config import KodiakError
from kodiak.i18n import t

if TYPE_CHECKING:  # avoid a hard import cycle; segments are duck-typed at runtime
    from kodiak.segmenter import Segment


class DatenbankFehler(KodiakError):
    """Raised on database-level failures (localized ``str()`` message)."""


# ---------------------------------------------------------------------------
# Schema DDL — verbatim from PROJEKTPLAN §5 (do not alter columns/constraints).
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id   TEXT    NOT NULL UNIQUE,
    title       TEXT,
    date        TEXT,
    meta_json   TEXT,
    text        TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id      INTEGER NOT NULL REFERENCES documents(id),
    position         INTEGER NOT NULL,
    char_start       INTEGER NOT NULL,
    char_end         INTEGER NOT NULL,
    text             TEXT    NOT NULL,
    relevant         INTEGER,
    relevance_source TEXT,
    created_at       TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS coders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    type        TEXT    NOT NULL CHECK (type IN ('llm', 'human')),
    name        TEXT    NOT NULL,
    provider    TEXT,
    model       TEXT,
    params_json TEXT,
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS prompt_versions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    hash          TEXT    NOT NULL UNIQUE,
    template_text TEXT    NOT NULL,
    codebook_yaml TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    coder_id          INTEGER NOT NULL REFERENCES coders(id),
    prompt_version_id INTEGER NOT NULL REFERENCES prompt_versions(id),
    started_at        TEXT,
    finished_at       TEXT,
    status            TEXT,
    stats_json        TEXT
);

CREATE TABLE IF NOT EXISTS codings (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id        INTEGER NOT NULL REFERENCES segments(id),
    coder_id          INTEGER NOT NULL REFERENCES coders(id),
    run_id            INTEGER REFERENCES runs(id),
    prompt_version_id INTEGER NOT NULL REFERENCES prompt_versions(id),
    variable          TEXT    NOT NULL,
    value             TEXT,
    quotes_json       TEXT,
    rationale         TEXT,
    raw_response      TEXT,
    valid             INTEGER NOT NULL,
    error             TEXT,
    repeat_index      INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT    NOT NULL,
    UNIQUE (segment_id, coder_id, variable, prompt_version_id, repeat_index)
);

CREATE TABLE IF NOT EXISTS notizen (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id INTEGER NOT NULL REFERENCES segments(id),
    coder_id INTEGER NOT NULL REFERENCES coders(id),
    typ TEXT NOT NULL CHECK (typ IN ('unsicher','fund')),
    text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    """UTC timestamp in ISO 8601 form (used for created_at/started_at/...)."""
    return datetime.now(timezone.utc).isoformat()


def _dumps(obj: Any) -> str | None:
    """Serialize a JSON column value; ``None`` stays ``NULL``."""
    if obj is None:
        return None
    return json.dumps(obj, ensure_ascii=False)


def _loads(raw: str | None, default: Any = None) -> Any:
    """Deserialize a JSON column value; ``NULL``/empty -> ``default``."""
    if raw is None or raw == "":
        return default
    return json.loads(raw)


def connect(path: Path) -> sqlite3.Connection:
    """Open the shared SQLite connection with the required pragmas."""
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


class Database:
    """Thread-safe access layer over a single shared SQLite connection."""

    def __init__(self, path: Path):
        self._conn = connect(path)
        self._lock = threading.Lock()

    def init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------ docs
    def insert_document(
        self,
        *,
        source_id: str,
        title: str | None,
        date: str | None,
        text: str,
        meta: dict,
    ) -> int:
        """Insert a document (dedup on ``source_id``); return its id."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO documents "
                "(source_id, title, date, meta_json, text, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source_id, title, date, _dumps(meta), text, _now()),
            )
            self._conn.commit()
        row = self._conn.execute(
            "SELECT id FROM documents WHERE source_id = ?", (source_id,)
        ).fetchone()
        return int(row["id"])

    def get_document(self, document_id: int) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT * FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if row is None:
            raise DatenbankFehler(t("error.db.document_not_found", document_id=document_id))
        return row

    def iter_documents(self) -> Iterator[sqlite3.Row]:
        rows = self._conn.execute(
            "SELECT * FROM documents ORDER BY id"
        ).fetchall()
        yield from rows

    def count_documents(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])

    def document_created_span(self) -> tuple[str | None, str | None]:
        """Return ``(MIN(created_at), MAX(created_at))`` over ``documents``.

        ``(None, None)`` on an empty table. ``created_at`` is the import
        timestamp (when the row was added), not the document's own ``date``.
        Used by the methods report to document the import period.
        """
        row = self._conn.execute(
            "SELECT MIN(created_at) AS von, MAX(created_at) AS bis FROM documents"
        ).fetchone()
        return (row["von"], row["bis"])

    # -------------------------------------------------------------- segments
    def insert_segments(
        self, document_id: int, segments: "list[Segment]"
    ) -> list[int]:
        """Insert segments in order; return their ids in the same order."""
        ids: list[int] = []
        now = _now()
        with self._lock:
            for seg in segments:
                cur = self._conn.execute(
                    "INSERT INTO segments "
                    "(document_id, position, char_start, char_end, text, "
                    " relevant, relevance_source, created_at) "
                    "VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)",
                    (
                        document_id,
                        seg.position,
                        seg.char_start,
                        seg.char_end,
                        seg.text,
                        now,
                    ),
                )
                ids.append(int(cur.lastrowid))
            self._conn.commit()
        return ids

    def get_segment(self, segment_id: int) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT * FROM segments WHERE id = ?", (segment_id,)
        ).fetchone()
        if row is None:
            raise DatenbankFehler(t("error.db.segment_not_found", segment_id=segment_id))
        return row

    def iter_segments(self, *, only_relevant: bool = False) -> Iterator[sqlite3.Row]:
        sql = "SELECT * FROM segments"
        if only_relevant:
            sql += " WHERE relevant = 1"
        sql += " ORDER BY id"
        yield from self._conn.execute(sql).fetchall()

    def iter_segments_with_document(
        self, *, only_relevant: bool = False, relevanz: str | None = None
    ) -> Iterator[sqlite3.Row]:
        """Segments joined with their document (title/date/source_id).

        ``only_relevant=True`` keeps only ``relevant = 1`` segments (unchanged,
        backward compatible). ``relevanz`` selects a single relevance bucket:
        ``"relevant"`` -> ``relevant = 1``, ``"irrelevant"`` -> ``relevant = 0``,
        ``"offen"`` -> ``relevant IS NULL``. Passing both ``only_relevant=True``
        and ``relevanz``, or an unknown ``relevanz`` value, is a programmer error
        and raises ``ValueError`` (not localized).
        """
        if only_relevant and relevanz is not None:
            raise ValueError(
                "iter_segments_with_document: pass either only_relevant or "
                "relevanz, not both"
            )
        sql = (
            "SELECT s.*, "
            "d.source_id AS source_id, d.title AS title, d.date AS date "
            "FROM segments s JOIN documents d ON s.document_id = d.id"
        )
        if only_relevant:
            sql += " WHERE s.relevant = 1"
        elif relevanz is not None:
            clause = {
                "relevant": " WHERE s.relevant = 1",
                "irrelevant": " WHERE s.relevant = 0",
                "offen": " WHERE s.relevant IS NULL",
            }.get(relevanz)
            if clause is None:
                raise ValueError(
                    f"iter_segments_with_document: unknown relevanz value {relevanz!r}"
                )
            sql += clause
        sql += " ORDER BY s.id"
        yield from self._conn.execute(sql).fetchall()

    def count_segments(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM segments").fetchone()[0])

    def count_segments_by_relevance(self) -> dict[str, int]:
        """Segment counts by relevance bucket.

        Keys are always present (0 when empty): ``relevant`` (relevant = 1),
        ``irrelevant`` (relevant = 0), ``offen`` (relevant IS NULL).
        """
        row = self._conn.execute(
            "SELECT "
            "SUM(CASE WHEN relevant = 1 THEN 1 ELSE 0 END) AS relevant, "
            "SUM(CASE WHEN relevant = 0 THEN 1 ELSE 0 END) AS irrelevant, "
            "SUM(CASE WHEN relevant IS NULL THEN 1 ELSE 0 END) AS offen "
            "FROM segments"
        ).fetchone()
        return {
            "relevant": int(row["relevant"] or 0),
            "irrelevant": int(row["irrelevant"] or 0),
            "offen": int(row["offen"] or 0),
        }

    def set_relevance(self, *, segment_id: int, relevant: bool, source: str) -> None:
        """Persist a relevance verdict for one segment (UPDATE + commit).

        Committed immediately so an interrupted relevance-filter run resumes
        without re-deciding already-stored segments (crash safety). ``source``
        is one of the schema vocabulary values (``schlagwort``/``llm``/
        ``llm_fehler``).
        """
        with self._lock:
            self._conn.execute(
                "UPDATE segments SET relevant = ?, relevance_source = ? WHERE id = ?",
                (int(relevant), source, segment_id),
            )
            self._conn.commit()

    def reset_relevance(self) -> int:
        """Clear relevance for ALL segments (used by ``filter --alle``).

        Sets ``relevant``/``relevance_source`` back to NULL and returns the
        number of affected rows.
        """
        with self._lock:
            cur = self._conn.execute(
                "UPDATE segments SET relevant = NULL, relevance_source = NULL"
            )
            self._conn.commit()
            return int(cur.rowcount)

    # ---------------------------------------------------------------- coders
    def get_or_create_coder(
        self,
        *,
        type: Literal["llm", "human"],
        name: str,
        provider: str | None = None,
        model: str | None = None,
        params: dict | None = None,
        active: bool | None = None,
    ) -> int:
        """Return the id of the coder identified by ``(type, name)``.

        Identity is ``(type, name)`` and the id never changes. When the coder
        already exists, any of ``provider``/``model``/``params``/``active``
        that is passed as a non-``None`` value and differs from the stored
        value refreshes that column (under the write lock) — so a coder first
        seen in a mock run is relabelled once the real provider/model is
        supplied, keeping ``datensatz.csv`` and the Methodenbericht accurate.
        Fields passed as ``None`` are left untouched, so a later reuse can
        never accidentally blank out existing metadata. On first creation,
        ``active`` defaults to active (1) when not given.
        """
        row = self._conn.execute(
            "SELECT id FROM coders WHERE type = ? AND name = ?", (type, name)
        ).fetchone()
        coder_id = None if row is None else int(row["id"])
        if coder_id is None:
            with self._lock:
                row = self._conn.execute(
                    "SELECT id FROM coders WHERE type = ? AND name = ?", (type, name)
                ).fetchone()
                if row is None:
                    cur = self._conn.execute(
                        "INSERT INTO coders "
                        "(type, name, provider, model, params_json, active) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            type,
                            name,
                            provider,
                            model,
                            _dumps(params),
                            1 if active is None else int(active),
                        ),
                    )
                    self._conn.commit()
                    return int(cur.lastrowid)
                coder_id = int(row["id"])
        # Existing coder: refresh metadata for the values that were supplied.
        self._refresh_coder(
            coder_id, provider=provider, model=model, params=params, active=active
        )
        return coder_id

    def _refresh_coder(
        self,
        coder_id: int,
        *,
        provider: str | None,
        model: str | None,
        params: dict | None,
        active: bool | None,
    ) -> None:
        """Update supplied (non-``None``) coder columns that differ from stored.

        Runs under the write lock; a no-op when nothing changed.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM coders WHERE id = ?", (coder_id,)
            ).fetchone()
            if row is None:
                return
            sets: list[str] = []
            vals: list[Any] = []
            if provider is not None and provider != row["provider"]:
                sets.append("provider = ?")
                vals.append(provider)
            if model is not None and model != row["model"]:
                sets.append("model = ?")
                vals.append(model)
            if params is not None:
                new_params = _dumps(params)
                if new_params != row["params_json"]:
                    sets.append("params_json = ?")
                    vals.append(new_params)
            if active is not None and int(active) != row["active"]:
                sets.append("active = ?")
                vals.append(int(active))
            if not sets:
                return
            vals.append(coder_id)
            self._conn.execute(
                f"UPDATE coders SET {', '.join(sets)} WHERE id = ?", vals
            )
            self._conn.commit()

    def get_coder(self, coder_id: int) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT * FROM coders WHERE id = ?", (coder_id,)
        ).fetchone()
        if row is None:
            raise DatenbankFehler(t("error.db.coder_not_found", coder_id=coder_id))
        return row

    def list_coders(
        self, *, type: str | None = None, active: bool | None = None
    ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM coders"
        clauses: list[str] = []
        params: list[Any] = []
        if type is not None:
            clauses.append("type = ?")
            params.append(type)
        if active is not None:
            clauses.append("active = ?")
            params.append(int(active))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id"
        return self._conn.execute(sql, params).fetchall()

    # ------------------------------------------------------- prompt versions
    def get_or_create_prompt_version(
        self, *, hash: str, template_text: str, codebook_yaml: str
    ) -> int:
        """Return the id of the prompt version identified by ``hash``."""
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO prompt_versions "
                "(hash, template_text, codebook_yaml, created_at) "
                "VALUES (?, ?, ?, ?)",
                (hash, template_text, codebook_yaml, _now()),
            )
            self._conn.commit()
        row = self._conn.execute(
            "SELECT id FROM prompt_versions WHERE hash = ?", (hash,)
        ).fetchone()
        return int(row["id"])

    def latest_prompt_version_id(
        self, *, template_text: str | None = None
    ) -> int | None:
        """Return the id of the newest prompt version, or ``None`` when none exist.

        ``template_text`` (default ``None`` → all versions) restricts the search
        to versions with that exact skeleton. Analyze/pruefliste fallbacks pass
        the fixed :func:`kodiak.prompts.render_template_text` so a paraphrase
        version from the prompt-stability module (plan §8.9) — which stores a
        different ``template_text`` — can never be picked up as the fallback.
        """
        if template_text is None:
            row = self._conn.execute(
                "SELECT MAX(id) AS mx FROM prompt_versions"
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT MAX(id) AS mx FROM prompt_versions WHERE template_text = ?",
                (template_text,),
            ).fetchone()
        return None if row["mx"] is None else int(row["mx"])

    def list_prompt_versions(self) -> list[sqlite3.Row]:
        """All prompt versions with their coding counts, ordered by id ascending.

        Each row carries ``id``, ``hash``, ``created_at`` and ``n_codings`` (the
        number of ``codings`` rows for that version; 0 when none) via a LEFT
        JOIN, so pilot-only or never-coded versions still appear. Used by the
        methods report to document every prompt/codebook version ever coded with.
        """
        return self._conn.execute(
            "SELECT pv.id AS id, pv.hash AS hash, pv.created_at AS created_at, "
            "COUNT(c.id) AS n_codings "
            "FROM prompt_versions pv "
            "LEFT JOIN codings c ON c.prompt_version_id = pv.id "
            "GROUP BY pv.id, pv.hash, pv.created_at "
            "ORDER BY pv.id ASC"
        ).fetchall()

    # ------------------------------------------------------------------ runs
    def create_run(self, *, coder_id: int, prompt_version_id: int) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO runs "
                "(coder_id, prompt_version_id, started_at, status) "
                "VALUES (?, ?, ?, 'running')",
                (coder_id, prompt_version_id, _now()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, *, status: str, stats: dict) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE runs SET finished_at = ?, status = ?, stats_json = ? "
                "WHERE id = ?",
                (_now(), status, _dumps(stats), run_id),
            )
            self._conn.commit()

    def list_runs(self, *, limit: int | None = None) -> list[sqlite3.Row]:
        """Return runs joined with their coder, newest first.

        Each row carries all ``runs.*`` columns plus ``coder_name`` and
        ``coder_type``. Ordered by ``runs.id`` descending; when ``limit`` is
        given only the newest ``limit`` runs are returned (used by the dashboard
        to show the latest run status).
        """
        sql = (
            "SELECT r.*, co.name AS coder_name, co.type AS coder_type "
            "FROM runs r JOIN coders co ON r.coder_id = co.id "
            "ORDER BY r.id DESC"
        )
        params: list[Any] = []
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return self._conn.execute(sql, params).fetchall()

    # --------------------------------------------------------------- codings
    def insert_coding(
        self,
        *,
        segment_id: int,
        coder_id: int,
        run_id: int,
        prompt_version_id: int,
        variable: str,
        value: str | None,
        quotes: list[str],
        rationale: str | None,
        raw_response: str | None,
        valid: bool,
        error: str | None,
        repeat_index: int = 0,
    ) -> bool:
        """Insert a coding via ``INSERT OR IGNORE``.

        Returns ``True`` if a row was inserted, ``False`` on a UNIQUE conflict
        (i.e. this combination was already coded — the resume path).
        """
        with self._lock:
            before = self._conn.total_changes
            self._conn.execute(
                "INSERT OR IGNORE INTO codings "
                "(segment_id, coder_id, run_id, prompt_version_id, variable, "
                " value, quotes_json, rationale, raw_response, valid, error, "
                " repeat_index, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    segment_id,
                    coder_id,
                    run_id,
                    prompt_version_id,
                    variable,
                    value,
                    _dumps(quotes),
                    rationale,
                    raw_response,
                    int(valid),
                    error,
                    repeat_index,
                    _now(),
                ),
            )
            self._conn.commit()
            return self._conn.total_changes > before

    def delete_coding(
        self,
        *,
        segment_id: int,
        coder_id: int,
        variable: str,
        prompt_version_id: int,
        repeat_index: int = 0,
    ) -> bool:
        """Delete exactly the coding identified by its UNIQUE resume key.

        The key is ``(segment_id, coder_id, variable, prompt_version_id,
        repeat_index)`` — the same UNIQUE constraint used by ``insert_coding``.
        Returns ``True`` if a row was deleted, ``False`` if none matched.

        This is the explicit replace path for HUMAN-coder corrections: when a
        corrected Prüfliste is re-imported (CLI ``--ersetzen``), the stale
        human coding is deleted here so ``insert_coding`` can store the new
        value for the same key (which would otherwise ``INSERT OR IGNORE``).
        Additive API only — no schema change.
        """
        with self._lock:
            before = self._conn.total_changes
            self._conn.execute(
                "DELETE FROM codings WHERE segment_id = ? AND coder_id = ? "
                "AND variable = ? AND prompt_version_id = ? AND repeat_index = ?",
                (segment_id, coder_id, variable, prompt_version_id, repeat_index),
            )
            self._conn.commit()
            return self._conn.total_changes > before

    def existing_coding_keys(
        self, prompt_version_id: int
    ) -> set[tuple[int, int, str, int]]:
        """Keys ``(segment_id, coder_id, variable, repeat_index)`` present for a pv."""
        rows = self._conn.execute(
            "SELECT segment_id, coder_id, variable, repeat_index "
            "FROM codings WHERE prompt_version_id = ?",
            (prompt_version_id,),
        ).fetchall()
        return {
            (int(r["segment_id"]), int(r["coder_id"]), r["variable"], int(r["repeat_index"]))
            for r in rows
        }

    def iter_codings(
        self,
        *,
        prompt_version_id: int | None = None,
        valid: bool | None = None,
    ) -> Iterator[sqlite3.Row]:
        sql = "SELECT * FROM codings"
        clauses: list[str] = []
        params: list[Any] = []
        if prompt_version_id is not None:
            clauses.append("prompt_version_id = ?")
            params.append(prompt_version_id)
        if valid is not None:
            clauses.append("valid = ?")
            params.append(int(valid))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id"
        yield from self._conn.execute(sql, params).fetchall()

    def codings_for_reliability(
        self,
        *,
        prompt_version_id: int,
        variable: str,
        coder_types: list[str] | None = None,
        segment_ids: set[int] | None = None,
    ) -> list[sqlite3.Row]:
        """Valid codings (repeat_index=0) for one variable, for reliability.

        Optionally restrict to given coder types and/or a segment set.
        """
        sql = (
            "SELECT c.*, co.type AS coder_type, co.name AS coder_name "
            "FROM codings c JOIN coders co ON c.coder_id = co.id "
            "WHERE c.prompt_version_id = ? AND c.variable = ? "
            "AND c.valid = 1 AND c.repeat_index = 0"
        )
        params: list[Any] = [prompt_version_id, variable]
        if coder_types:
            placeholders = ", ".join("?" for _ in coder_types)
            sql += f" AND co.type IN ({placeholders})"
            params.extend(coder_types)
        rows = self._conn.execute(sql, params).fetchall()
        if segment_ids is not None:
            rows = [r for r in rows if int(r["segment_id"]) in segment_ids]
        return rows

    def count_codings(
        self, *, prompt_version_id: int | None = None, valid: bool | None = None
    ) -> int:
        """Count codings, optionally filtered by prompt version and/or validity."""
        sql = "SELECT COUNT(*) FROM codings"
        clauses: list[str] = []
        params: list[Any] = []
        if prompt_version_id is not None:
            clauses.append("prompt_version_id = ?")
            params.append(prompt_version_id)
        if valid is not None:
            clauses.append("valid = ?")
            params.append(int(valid))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        return int(self._conn.execute(sql, params).fetchone()[0])

    def coding_stats_by_coder(
        self, *, prompt_version_id: int | None = None
    ) -> list[sqlite3.Row]:
        """Per-coder valid/invalid coding counts, ordered by coder name.

        Each row carries ``coder_id``, ``name``, ``type``, ``n_valid`` and
        ``n_invalid``, aggregated over ``codings`` (all repeat indices) and
        restricted to ``prompt_version_id`` when given. Only coders that have at
        least one coding for the filter appear (inner join on ``codings``).
        """
        sql = (
            "SELECT co.id AS coder_id, co.name AS name, co.type AS type, "
            "SUM(CASE WHEN c.valid = 1 THEN 1 ELSE 0 END) AS n_valid, "
            "SUM(CASE WHEN c.valid = 0 THEN 1 ELSE 0 END) AS n_invalid "
            "FROM codings c JOIN coders co ON c.coder_id = co.id"
        )
        params: list[Any] = []
        if prompt_version_id is not None:
            sql += " WHERE c.prompt_version_id = ?"
            params.append(prompt_version_id)
        sql += " GROUP BY co.id, co.name, co.type ORDER BY co.name"
        return self._conn.execute(sql, params).fetchall()

    # ---------------------------------------------------------------- notizen
    def add_notiz(
        self, *, segment_id: int, coder_id: int, typ: str, text: str = ""
    ) -> int:
        """Insert a coder note (``typ`` in ``unsicher``/``fund``); return its id.

        An invalid ``typ`` raises ``DatenbankFehler`` with a localized message
        *before* the SQL CHECK constraint would fire, so callers get a clean
        error regardless of SQLite's constraint reporting.
        """
        if typ not in ("unsicher", "fund"):
            raise DatenbankFehler(t("error.db.notiz_typ", typ=typ))
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO notizen (segment_id, coder_id, typ, text, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (segment_id, coder_id, typ, text, _now()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_notizen(
        self,
        *,
        segment_id: int | None = None,
        coder_id: int | None = None,
        typ: str | None = None,
    ) -> list[sqlite3.Row]:
        """Notes matching the given (AND-combined) filters, newest first."""
        sql = "SELECT * FROM notizen"
        clauses: list[str] = []
        params: list[Any] = []
        if segment_id is not None:
            clauses.append("segment_id = ?")
            params.append(segment_id)
        if coder_id is not None:
            clauses.append("coder_id = ?")
            params.append(coder_id)
        if typ is not None:
            clauses.append("typ = ?")
            params.append(typ)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC"
        return self._conn.execute(sql, params).fetchall()

    def delete_notiz(self, notiz_id: int) -> bool:
        """Delete the note with ``notiz_id``; ``True`` if a row was removed."""
        with self._lock:
            before = self._conn.total_changes
            self._conn.execute("DELETE FROM notizen WHERE id = ?", (notiz_id,))
            self._conn.commit()
            return self._conn.total_changes > before

    # ------------------------------------------------- review read/write help
    def update_rationale(
        self,
        *,
        segment_id: int,
        coder_id: int,
        prompt_version_id: int,
        rationale: str | None,
    ) -> int:
        """Set ``rationale`` on this coder's base codings for one segment.

        Updates every ``codings`` row matching ``(segment_id, coder_id,
        prompt_version_id)`` with ``repeat_index = 0`` (all variables of the
        segment). Returns the number of rows updated. Used by the blind-coding
        UI to attach a segment comment to the human coder's codings.
        """
        with self._lock:
            cur = self._conn.execute(
                "UPDATE codings SET rationale = ? "
                "WHERE segment_id = ? AND coder_id = ? "
                "AND prompt_version_id = ? AND repeat_index = 0",
                (rationale, segment_id, coder_id, prompt_version_id),
            )
            self._conn.commit()
            return int(cur.rowcount)

    def codings_by_coder(
        self, *, coder_id: int, prompt_version_id: int
    ) -> list[sqlite3.Row]:
        """All base codings of one coder under a pv (valid AND invalid).

        Restricted to ``repeat_index = 0``; ordered by id. Used to determine
        which segments a human coder has already completed across all variables.
        """
        return self._conn.execute(
            "SELECT * FROM codings "
            "WHERE coder_id = ? AND prompt_version_id = ? AND repeat_index = 0 "
            "ORDER BY id",
            (coder_id, prompt_version_id),
        ).fetchall()

    def codings_for_document(
        self, *, document_id: int, prompt_version_id: int
    ) -> list[sqlite3.Row]:
        """Base codings of all segments of one document, joined with metadata.

        Includes valid AND invalid rows (``repeat_index = 0``). Each row carries
        all ``codings.*`` columns plus ``segments.position``,
        ``segments.char_start``, ``segments.char_end``, ``segments.text`` (as
        ``segment_text``) and ``coders.name``/``coders.type`` (as ``coder_name``/
        ``coder_type``). Ordered by segment position, coder name, variable.
        """
        return self._conn.execute(
            "SELECT c.*, "
            "s.position AS position, s.char_start AS char_start, "
            "s.char_end AS char_end, s.text AS segment_text, "
            "co.name AS coder_name, co.type AS coder_type "
            "FROM codings c "
            "JOIN segments s ON c.segment_id = s.id "
            "JOIN coders co ON c.coder_id = co.id "
            "WHERE s.document_id = ? AND c.prompt_version_id = ? "
            "AND c.repeat_index = 0 "
            "ORDER BY s.position, co.name, c.variable",
            (document_id, prompt_version_id),
        ).fetchall()
