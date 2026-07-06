"""Optional time aggregation + external series merge (plan §8.7, M4).

Turns the per-segment consensus labels of one prompt version into a periodic
time series (``zeitreihe.csv``). Everything here is opt-in: with
``auswertung.zeiteinheit == "keine"`` no file is written and the date-free
minimal path (acceptance criterion #8) is never forced into a time series.

Aggregation basis is the **consensus label per segment** — the same value the
wide export stores in its ``konsens__<variable>`` column: the mode for nominal
variables, the median for ordinal ones, computed over the *valid* codings of
type ``llm`` for the analysed prompt version (``export.consensus``). Segments
whose consensus is ambiguous are excluded from that variable's aggregate, so the
series stays model-agnostic. Human codings and the reserved ``_relevanz``
variable never enter the aggregate.

See docs/dev/M4_CONTRACT.md §1.6 for the binding interface + semantics.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd

from kodiak.config import (
    Codebuch,
    Config,
    KodiakError,
    KonfigurationsFehler,
    resolve_data_path,
)
from kodiak.db import Database
from kodiak.export import consensus
from kodiak.i18n import t


# --------------------------------------------------------------------------- #
# Bucketing
# --------------------------------------------------------------------------- #
def bucket_date(date_str: str, zeiteinheit: str) -> str:
    """Map an ISO date string to a period label for ``zeiteinheit``.

    Labels sort correctly as plain strings:

    * ``woche``   -> ``"2024-W05"`` (ISO week; the ISO year is used, so
      ``2024-12-30`` -> ``"2025-W01"`` and ``2024-01-01`` -> ``"2024-W01"``).
    * ``monat``   -> ``"2024-03"``.
    * ``quartal`` -> ``"2024-Q1"``.
    * ``jahr``    -> ``"2024"``.

    Raises ``ValueError`` for ``zeiteinheit == "keine"`` (there is no bucket)
    and, via :func:`datetime.date.fromisoformat`, for a non-ISO ``date_str``.
    """
    if zeiteinheit == "keine":
        raise ValueError("bucket_date: zeiteinheit 'keine' has no buckets")
    d = date.fromisoformat(date_str)
    if zeiteinheit == "woche":
        iso = d.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if zeiteinheit == "monat":
        return f"{d.year:04d}-{d.month:02d}"
    if zeiteinheit == "quartal":
        quartal = (d.month - 1) // 3 + 1
        return f"{d.year:04d}-Q{quartal}"
    if zeiteinheit == "jahr":
        return f"{d.year:04d}"
    raise ValueError(f"bucket_date: unknown zeiteinheit {zeiteinheit!r}")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _segment_date(doc_row, datumsfeld: str | None) -> str | None:
    """Resolve the date for a segment from its document row.

    ``datumsfeld`` in ``{None, "date"}`` uses ``documents.date``; otherwise the
    value of that key inside ``documents.meta_json`` (any missing/None value
    yields ``None``). ISO validation happens later in :func:`bucket_date`.
    """
    if datumsfeld in (None, "date"):
        return doc_row["date"]
    try:
        meta = json.loads(doc_row["meta_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(meta, dict):
        return None
    value = meta.get(datumsfeld)
    return None if value is None else str(value)


def _consensus_per_segment(
    db: Database, codebuch: Codebuch, *, prompt_version_id: int
) -> dict[tuple[int, str], str]:
    """Unambiguous consensus label per ``(segment_id, variable)``.

    Built from valid codings (``repeat_index == 0``) by coders of type ``llm``
    for ``prompt_version_id`` — the same population the wide export's
    ``konsens__<var>`` column uses. Human codings and the reserved
    ``_relevanz`` variable are excluded (the latter is not a codebook variable).
    Ambiguous consensus (``eindeutig == False``) is dropped.
    """
    llm_coder_ids = {int(c["id"]) for c in db.list_coders() if c["type"] == "llm"}
    typ_by_var = {v.name: v.typ for v in codebuch.variablen}

    seg_var_values: dict[tuple[int, str], list[str]] = {}
    for c in db.iter_codings(prompt_version_id=prompt_version_id, valid=True):
        if int(c["coder_id"]) not in llm_coder_ids:
            continue
        if int(c["repeat_index"]) != 0:
            continue
        var = c["variable"]
        if var not in typ_by_var:  # excludes _relevanz and unknown variables
            continue
        val = c["value"]
        if val is None:
            continue
        seg_var_values.setdefault((int(c["segment_id"]), var), []).append(val)

    out: dict[tuple[int, str], str] = {}
    for (sid, var), values in seg_var_values.items():
        value, eindeutig = consensus(values, typ_by_var[var])
        if eindeutig and value is not None:
            out[(sid, var)] = value
    return out


def _timeseries_columns(config: Config, codebuch: Codebuch) -> list[str]:
    """The fixed, contract-ordered base columns (external series appended later)."""
    columns = ["zeiteinheit", "n_segmente"]
    if config.relevanzfilter.aktiv:
        columns += ["n_relevant", "salienz"]
    for v in codebuch.variablen:
        if v.typ == "ordinal":
            columns += [f"{v.name}_mittelwert", f"{v.name}_n"]
        else:  # nominal
            for kat in v.kategorien:
                columns.append(f"{v.name}_anteil_{kat.wert}")
            columns.append(f"{v.name}_n")
    return columns


def _merge_external_series(
    df: pd.DataFrame,
    config: Config,
    *,
    project_dir: Path,
    zeiteinheit: str,
    warnungen: list[str],
) -> pd.DataFrame:
    """Append one column per configured external series (mean per bucket).

    Missing file -> ``warn_reihe_fehlt`` warning + column skipped. Wrong header
    (no ``datum,wert`` columns) or an unreadable file -> ``KodiakError`` with
    ``error.aggregate.reihe_format``. Buckets absent from the series stay empty.
    """
    for reihe in config.auswertung.externe_reihen:
        try:
            path = resolve_data_path(reihe.datei, project_dir)
        except KonfigurationsFehler:
            warnungen.append(
                t("workflow.analyze.warn_reihe_fehlt", name=reihe.name, datei=reihe.datei)
            )
            continue
        try:
            ext = pd.read_csv(path)
        except Exception as exc:  # noqa: BLE001 - malformed file is a data error
            raise KodiakError(
                t("error.aggregate.reihe_format", name=reihe.name, datei=reihe.datei)
            ) from exc
        cols = {str(c) for c in ext.columns}
        if not {"datum", "wert"}.issubset(cols):
            raise KodiakError(
                t("error.aggregate.reihe_format", name=reihe.name, datei=reihe.datei)
            )
        bucket_values: dict[str, list[float]] = {}
        for _, r in ext.iterrows():
            try:
                bucket = bucket_date(str(r["datum"]), zeiteinheit)
                wert = float(r["wert"])
            except (ValueError, TypeError):
                continue
            bucket_values.setdefault(bucket, []).append(wert)
        means = {b: sum(vs) / len(vs) for b, vs in bucket_values.items()}
        df[reihe.name] = df["zeiteinheit"].map(means)
    return df


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #
def build_timeseries(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    prompt_version_id: int,
    project_dir: Path | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Build the periodic time-series DataFrame (sorted ascending by bucket).

    Returns ``(df, warnings)`` where ``warnings`` are already localized. One row
    per bucket that contains at least one dated segment; columns exactly as in
    the contract §1.6 order. ``project_dir`` (additive keyword, default ``None``)
    is only needed to resolve ``auswertung.externe_reihen`` — without it external
    series are skipped.
    """
    zeiteinheit = config.auswertung.zeiteinheit
    datumsfeld = config.auswertung.datumsfeld
    filter_aktiv = config.relevanzfilter.aktiv
    warnungen: list[str] = []

    docs = {int(d["id"]): d for d in db.iter_documents()}
    seg_consensus = _consensus_per_segment(
        db, codebuch, prompt_version_id=prompt_version_id
    )

    # Assign every segment to a bucket (or count it as undated).
    bucket_segments: dict[str, list[int]] = {}
    bucket_relevant: dict[str, int] = {}
    undated = 0
    for seg in db.iter_segments_with_document():
        doc = docs.get(int(seg["document_id"]))
        raw = _segment_date(doc, datumsfeld) if doc is not None else None
        if raw is None:
            undated += 1
            continue
        try:
            bucket = bucket_date(raw, zeiteinheit)
        except ValueError:
            undated += 1
            continue
        bucket_segments.setdefault(bucket, []).append(int(seg["id"]))
        if filter_aktiv and seg["relevant"] == 1:
            bucket_relevant[bucket] = bucket_relevant.get(bucket, 0) + 1

    if undated:
        warnungen.append(t("workflow.analyze.warn_undatiert", n=undated))

    rows: list[dict] = []
    for bucket in sorted(bucket_segments):
        sids = bucket_segments[bucket]
        row: dict = {"zeiteinheit": bucket, "n_segmente": len(sids)}
        if filter_aktiv:
            n_relevant = bucket_relevant.get(bucket, 0)
            row["n_relevant"] = n_relevant
            row["salienz"] = n_relevant / len(sids)
        for v in codebuch.variablen:
            agg = [
                seg_consensus[(sid, v.name)]
                for sid in sids
                if (sid, v.name) in seg_consensus
            ]
            n = len(agg)
            if v.typ == "ordinal":
                row[f"{v.name}_mittelwert"] = (
                    sum(int(x) for x in agg) / n if n else float("nan")
                )
                row[f"{v.name}_n"] = n
            else:  # nominal
                for kat in v.kategorien:
                    key = str(kat.wert)
                    cnt = sum(1 for x in agg if x == key)
                    row[f"{v.name}_anteil_{kat.wert}"] = cnt / n if n else float("nan")
                row[f"{v.name}_n"] = n
        rows.append(row)

    df = pd.DataFrame(rows, columns=_timeseries_columns(config, codebuch))

    if config.auswertung.externe_reihen and project_dir is not None:
        df = _merge_external_series(
            df,
            config,
            project_dir=Path(project_dir),
            zeiteinheit=zeiteinheit,
            warnungen=warnungen,
        )

    return df, warnungen


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #
def export_timeseries(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    prompt_version_id: int,
    project_dir: Path,
    out_dir: Path,
) -> tuple[Path | None, list[str]]:
    """Write ``out_dir/zeitreihe.csv`` and return ``(path, warnings)``.

    ``auswertung.zeiteinheit == "keine"`` short-circuits to ``(None, [])`` and
    writes nothing (the file must be absent afterwards, AC #8). Otherwise the
    CSV is UTF-8 with point decimals and ISO bucket labels sorted ascending, and
    a ``zeitreihe.parquet`` twin is written next to it (plan §8.8); the returned
    path stays the CSV.
    """
    if config.auswertung.zeiteinheit == "keine":
        return (None, [])

    df, warnungen = build_timeseries(
        db,
        config,
        codebuch,
        prompt_version_id=prompt_version_id,
        project_dir=project_dir,
    )

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "zeitreihe.csv"
    df.to_csv(path, index=False, encoding="utf-8", sep=",")
    # Parquet twin from the same DataFrame (plan §8.8); return stays the CSV.
    df.to_parquet(path.with_suffix(".parquet"), engine="pyarrow", index=False)
    return (path, warnungen)
