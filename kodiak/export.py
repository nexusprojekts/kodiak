"""CSV exports of coded datasets (long + wide) and consensus computation.

Two documented datasets are written to ``ergebnisse/``:

* ``datensatz.csv`` (*long*) — one row per coding (valid **and** invalid) of the
  given prompt version. The ``valid`` column distinguishes them; invalid rows
  are kept so the export is a fully documented audit trail.
* ``datensatz_wide.csv`` (*wide*) — one row per segment with a column per
  ``<coder>__<variable>`` plus a per-variable consensus
  (``konsens__<variable>`` / ``konsens_eindeutig__<variable>``).

Consensus (plan §8.7): nominal variables use the mode (a tie flags the
consensus as non-unique); ordinal variables use the median (a non-integer
median falls back to ``median_low`` and is flagged non-unique).

The ``datum`` column is omitted entirely when every document date is ``None``
(acceptance criterion #8: the minimal date-free path never fabricates a date).

Each CSV is additionally written as a Parquet file next to it (plan §8.8):
``datensatz.parquet`` / ``datensatz_wide.parquet`` from the very same
DataFrame. The returned paths stay the CSV paths (frozen return type); the
Parquet files are a bonus artifact for downstream tooling.

See docs/dev/M1_CONTRACT.md §1.9 for the interface contract.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from statistics import median, median_low

import pandas as pd

from kodiak.config import RELEVANZ_VARIABLE, Codebuch, Config
from kodiak.db import Database


# --------------------------------------------------------------------------- #
# Consensus
# --------------------------------------------------------------------------- #
def consensus(values: list[str], typ: str) -> tuple[str | None, bool]:
    """Aggregate coder values for one segment/variable into a consensus value.

    Returns ``(value, eindeutig)`` where ``value`` is the consensus (string form,
    matching the DB representation) and ``eindeutig`` marks it as unambiguous.

    * ``nominal``: the mode; a tie among the most frequent values yields the
      first in sorted order with ``eindeutig=False``.
    * ``ordinal``: the median of the integer values; an integer median is
      unambiguous, a half-step median falls back to ``median_low`` and is
      flagged ``eindeutig=False``.
    * empty input -> ``(None, False)``.
    """
    if not values:
        return (None, False)

    if typ == "ordinal":
        ints = [int(v) for v in values]
        m = median(ints)
        if float(m).is_integer():
            return (str(int(m)), True)
        return (str(median_low(ints)), False)

    # nominal -> mode with tie detection
    counts = Counter(values)
    max_count = max(counts.values())
    top = sorted(v for v, c in counts.items() if c == max_count)
    if len(top) == 1:
        return (top[0], True)
    return (top[0], False)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _has_any_date(db: Database) -> bool:
    """True if at least one document carries a (non-``None``) date."""
    return any(r["date"] is not None for r in db.iter_documents())


def _parse_quotes(raw: str | None) -> list[str]:
    """Deserialize the ``quotes_json`` column into a list of strings."""
    if raw is None or raw == "":
        return []
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    return [str(q) for q in data] if isinstance(data, list) else []


def _prompt_version_hash(db: Database, prompt_version_id: int) -> str | None:
    """Look up the stored hash for a prompt version id (read on main thread)."""
    row = db._conn.execute(
        "SELECT hash FROM prompt_versions WHERE id = ?", (prompt_version_id,)
    ).fetchone()
    return None if row is None else row["hash"]


# --------------------------------------------------------------------------- #
# Long export
# --------------------------------------------------------------------------- #
def export_long(
    db: Database, codebuch: Codebuch, *, prompt_version_id: int, out_dir: Path
) -> Path:
    """Write ``datensatz.csv`` (one row per coding, valid and invalid)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    seg_lookup = {int(r["id"]): r for r in db.iter_segments_with_document()}
    coder_lookup = {int(r["id"]): r for r in db.list_coders()}
    pv_hash = _prompt_version_hash(db, prompt_version_id)
    include_datum = _has_any_date(db)

    rows: list[dict] = []
    for c in db.iter_codings(prompt_version_id=prompt_version_id):
        # Human relevance judgments (reserved variable) surface only in the
        # reliability/methods reports, never in the coded dataset (M4 §1.6).
        if c["variable"] == RELEVANZ_VARIABLE:
            continue
        seg = seg_lookup.get(int(c["segment_id"]))
        coder = coder_lookup.get(int(c["coder_id"]))
        row = {
            "segment_id": int(c["segment_id"]),
            "document_id": int(seg["document_id"]) if seg is not None else None,
            "source_id": seg["source_id"] if seg is not None else None,
            "position": int(seg["position"]) if seg is not None else None,
            "char_start": int(seg["char_start"]) if seg is not None else None,
            "char_end": int(seg["char_end"]) if seg is not None else None,
            "datum": seg["date"] if seg is not None else None,
            "coder_name": coder["name"] if coder is not None else None,
            "coder_type": coder["type"] if coder is not None else None,
            "provider": coder["provider"] if coder is not None else None,
            "model": coder["model"] if coder is not None else None,
            "variable": c["variable"],
            "value": c["value"],
            "valid": int(c["valid"]),
            "belege": " || ".join(_parse_quotes(c["quotes_json"])),
            "begruendung": c["rationale"],
            "repeat_index": int(c["repeat_index"]),
            "prompt_version_hash": pv_hash,
        }
        rows.append(row)

    columns = [
        "segment_id", "document_id", "source_id", "position", "char_start",
        "char_end", "datum", "coder_name", "coder_type", "provider", "model",
        "variable", "value", "valid", "belege", "begruendung", "repeat_index",
        "prompt_version_hash",
    ]
    if not include_datum:
        columns.remove("datum")

    df = pd.DataFrame(rows, columns=columns)
    path = out_dir / "datensatz.csv"
    df.to_csv(path, index=False, encoding="utf-8", sep=",")
    # Parquet twin from the same DataFrame (plan §8.8); return stays the CSV.
    df.to_parquet(path.with_suffix(".parquet"), engine="pyarrow", index=False)
    return path


# --------------------------------------------------------------------------- #
# Wide export
# --------------------------------------------------------------------------- #
def export_wide(
    db: Database, codebuch: Codebuch, *, prompt_version_id: int, out_dir: Path
) -> Path:
    """Write ``datensatz_wide.csv`` (one row per segment with consensus)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    include_datum = _has_any_date(db)
    seg_rows = list(db.iter_segments_with_document())
    coder_lookup = {int(r["id"]): r for r in db.list_coders()}

    var_names = [v.name for v in codebuch.variablen]
    typ_by_var = {v.name: v.typ for v in codebuch.variablen}

    # The consensus (``konsens__<var>``) is computed over the LLM coders only,
    # mirroring aggregate._consensus_per_segment / the time series (plan §8.8);
    # a human countersample vote must never move the model consensus.
    llm_coder_ids = {int(r["id"]) for r in db.list_coders() if r["type"] == "llm"}

    # Collect valid, repeat_index==0 codings of this prompt version.
    cell: dict[tuple[int, int, str], str | None] = {}
    seg_var_values: dict[tuple[int, str], list[str]] = {}
    coder_ids_present: set[int] = set()
    for c in db.iter_codings(prompt_version_id=prompt_version_id, valid=True):
        if int(c["repeat_index"]) != 0:
            continue
        # Reserved relevance variable is not a codebook column; keep it out of
        # the wide dataset entirely (and out of coder_ids_present, so a human
        # relevance-only coder never spawns empty variable columns) (M4 §1.6).
        if c["variable"] == RELEVANZ_VARIABLE:
            continue
        sid = int(c["segment_id"])
        cid = int(c["coder_id"])
        var = c["variable"]
        val = c["value"]
        cell[(sid, cid, var)] = val
        coder_ids_present.add(cid)
        # Consensus population: LLM codings only (human votes render as their own
        # per-coder columns but never enter konsens__<var>).
        if cid in llm_coder_ids and val is not None:
            seg_var_values.setdefault((sid, var), []).append(val)

    coder_ids_sorted = sorted(coder_ids_present)

    # Build the ordered column layout.
    base_cols = ["segment_id", "document_id", "source_id"]
    if include_datum:
        base_cols.append("datum")
    base_cols.append("text")

    # (column_name, coder_id, variable) for the per-coder cells.
    coder_var_cols: list[tuple[str, int, str]] = []
    for cid in coder_ids_sorted:
        cname = coder_lookup[cid]["name"]
        for var in var_names:
            coder_var_cols.append((f"{cname}__{var}", cid, var))

    konsens_cols: list[str] = []
    for var in var_names:
        konsens_cols.append(f"konsens__{var}")
        konsens_cols.append(f"konsens_eindeutig__{var}")

    rows: list[dict] = []
    for s in seg_rows:
        sid = int(s["id"])
        row: dict = {
            "segment_id": sid,
            "document_id": int(s["document_id"]),
            "source_id": s["source_id"],
            "text": s["text"],
        }
        if include_datum:
            row["datum"] = s["date"]
        for colname, cid, var in coder_var_cols:
            row[colname] = cell.get((sid, cid, var))
        for var in var_names:
            kv, eindeutig = consensus(seg_var_values.get((sid, var), []), typ_by_var[var])
            row[f"konsens__{var}"] = kv
            row[f"konsens_eindeutig__{var}"] = eindeutig
        rows.append(row)

    all_cols = base_cols + [c[0] for c in coder_var_cols] + konsens_cols
    df = pd.DataFrame(rows, columns=all_cols)
    path = out_dir / "datensatz_wide.csv"
    df.to_csv(path, index=False, encoding="utf-8", sep=",")
    # Parquet twin from the same DataFrame (plan §8.8); return stays the CSV.
    df.to_parquet(path.with_suffix(".parquet"), engine="pyarrow", index=False)
    return path


# --------------------------------------------------------------------------- #
# Combined export
# --------------------------------------------------------------------------- #
def export_all(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    prompt_version_id: int,
    out_dir: Path,
) -> list[Path]:
    """Write both datasets (CSV + Parquet); return all four paths.

    Order: ``[long_csv, wide_csv, long_parquet, wide_parquet]`` (plan §8.8). The
    Parquet files are written by :func:`export_long` / :func:`export_wide` next
    to their CSVs; the paths are derived here so callers can display all outputs.
    """
    long_path = export_long(
        db, codebuch, prompt_version_id=prompt_version_id, out_dir=out_dir
    )
    wide_path = export_wide(
        db, codebuch, prompt_version_id=prompt_version_id, out_dir=out_dir
    )
    return [
        long_path,
        wide_path,
        long_path.with_suffix(".parquet"),
        wide_path.with_suffix(".parquet"),
    ]
