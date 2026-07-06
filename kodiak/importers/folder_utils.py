"""Shared helpers for the folder-based importers (``txt_folder`` / ``docx_folder``).

Both importers walk a folder, turn one file into one :class:`Document` and share
the exact same parameter handling: folder resolution, glob pattern, recursion,
optional date extraction from the filename stem, and an optional metadata CSV.
The only per-importer difference is how a file's text is read, which the caller
supplies as a ``read_text(path, source_id) -> str`` callback.

Conventions (M5 contract §1): ``pathlib`` only; ``source_id`` is the POSIX
relative path under ``ordner``; ``meta`` always carries ``{"dateiname":
source_id}``; dates are ISO ``YYYY-MM-DD`` strings or ``None``; files are yielded
in deterministic sorted order. All user-facing text goes through ``kodiak.i18n``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pandas as pd

from kodiak.i18n import t
from kodiak.importers.base import Document, ImportFehler

# Columns of the metadata CSV that map onto dedicated ``Document`` fields; every
# other column is copied verbatim into ``Document.meta``.
_RESERVED_META_COLUMNS = ("dateiname", "titel", "datum")


def _is_iso_date(value: str) -> bool:
    """Return ``True`` iff ``value`` is a valid ISO ``YYYY-MM-DD`` date."""
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False


def _build_iso(jahr: str, monat: str, tag: str) -> str | None:
    """Zero-pad matched ``jahr``/``monat``/``tag`` groups to ISO ``YYYY-MM-DD``.

    Non-numeric groups yield ``None``; so does an out-of-range calendar date
    (e.g. month 13 or day 45): a malformed match is treated like a non-match
    (dates are optional and must never abort an import), matching the
    ``metadaten_csv`` path and the downstream ``date.fromisoformat`` contract.
    """
    try:
        candidate = f"{int(jahr):04d}-{int(monat):02d}-{int(tag):02d}"
    except (TypeError, ValueError):
        return None
    return candidate if _is_iso_date(candidate) else None


def _resolve_folder(params: dict, project_dir: Path) -> Path:
    """Resolve the ``ordner`` param (default ``daten/eingang``) to a directory.

    Relative paths resolve against ``project_dir``. A missing/non-directory path
    raises :class:`ImportFehler` (``error.folder_import.ordner_fehlt``).
    """
    ordner = params.get("ordner") or "daten/eingang"
    folder = Path(ordner)
    if not folder.is_absolute():
        folder = Path(project_dir) / ordner
    if not folder.is_dir():
        raise ImportFehler(t("error.folder_import.ordner_fehlt", pfad=folder))
    return folder


def _compile_date_regex(datum_regex: str | None) -> re.Pattern | None:
    """Compile and validate the optional ``datum_regex``.

    The pattern must define the named groups ``jahr``, ``monat`` and ``tag``;
    otherwise (or if the regex is syntactically invalid) :class:`ImportFehler`
    (``error.folder_import.regex_ungueltig``) is raised once, up front.
    """
    if not datum_regex:
        return None
    try:
        pattern = re.compile(str(datum_regex))
    except re.error as exc:
        raise ImportFehler(
            t("error.folder_import.regex_ungueltig", regex=datum_regex)
        ) from exc
    if not {"jahr", "monat", "tag"} <= set(pattern.groupindex):
        raise ImportFehler(
            t("error.folder_import.regex_ungueltig", regex=datum_regex)
        )
    return pattern


def _extract_date(pattern: re.Pattern | None, stem: str) -> str | None:
    """Extract an ISO date from a filename ``stem`` via ``pattern``.

    A non-matching stem yields ``None`` (no error). Matched groups are zero-padded
    to ``YYYY-MM-DD``.
    """
    if pattern is None:
        return None
    match = pattern.search(stem)
    if not match:
        return None
    return _build_iso(match.group("jahr"), match.group("monat"), match.group("tag"))


def _load_metadata(metadaten_csv: str | None, project_dir: Path) -> dict[str, dict]:
    """Load the optional metadata CSV into ``{source_id: {titel, datum, extra}}``.

    The CSV must have a ``dateiname`` column (matched against the emitted
    ``source_id``); ``titel`` and ``datum`` are optional dedicated columns and any
    remaining column becomes extra ``meta``. Errors raise :class:`ImportFehler`:
    missing file (``metadaten_fehlt``), unreadable/malformed CSV
    (``metadaten_unlesbar``), missing ``dateiname`` column
    (``metadaten_spalte_fehlt``), non-ISO ``datum`` value (``datum_ungueltig``).
    """
    if not metadaten_csv:
        return {}
    path = Path(metadaten_csv)
    if not path.is_absolute():
        path = Path(project_dir) / metadaten_csv
    if not path.exists():
        raise ImportFehler(t("error.folder_import.metadaten_fehlt", pfad=path))

    try:
        frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        raise ImportFehler(
            t("error.folder_import.metadaten_unlesbar", datei=path, grund=exc)
        ) from exc
    if "dateiname" not in frame.columns:
        raise ImportFehler(
            t(
                "error.folder_import.metadaten_spalte_fehlt",
                datei=path,
                spalte="dateiname",
            )
        )

    has_titel = "titel" in frame.columns
    has_datum = "datum" in frame.columns
    extra_cols = [c for c in frame.columns if c not in _RESERVED_META_COLUMNS]

    result: dict[str, dict] = {}
    for row in frame.to_dict(orient="records"):
        key = str(row["dateiname"]).strip()
        if not key:
            continue
        titel = None
        if has_titel:
            titel_raw = str(row["titel"]).strip()
            titel = titel_raw or None
        datum = None
        if has_datum:
            datum_raw = str(row["datum"]).strip()
            if datum_raw:
                if not _is_iso_date(datum_raw):
                    raise ImportFehler(
                        t(
                            "error.folder_import.datum_ungueltig",
                            wert=datum_raw,
                            datei=key,
                        )
                    )
                datum = datum_raw
        extra = {col: row[col] for col in extra_cols}
        result[key] = {"titel": titel, "datum": datum, "extra": extra}
    return result


def iter_folder_documents(
    params: dict,
    *,
    project_dir: Path,
    default_muster: str,
    read_text: Callable[[Path, str], str],
) -> Iterator[Document]:
    """Yield one :class:`Document` per matching file in a folder.

    Shared body for both folder importers. ``read_text(path, source_id)`` supplies
    the file text and may raise :class:`ImportFehler`
    (``error.folder_import.lesefehler``) for an unreadable file.

    Shared params (all optional): ``ordner`` (default ``daten/eingang``),
    ``muster`` (default ``default_muster``), ``rekursiv`` (default ``False``),
    ``datum_regex``, ``metadaten_csv``. Files are yielded in sorted POSIX-relative
    path order; CSV metadata takes precedence over ``datum_regex`` / stem title.
    """
    if not isinstance(params, dict):
        params = {}

    folder = _resolve_folder(params, project_dir)
    muster = params.get("muster") or default_muster
    rekursiv = bool(params.get("rekursiv", False))
    pattern = _compile_date_regex(params.get("datum_regex"))
    metadata = _load_metadata(params.get("metadaten_csv"), project_dir)

    globber = folder.rglob if rekursiv else folder.glob
    entries = [
        (p.relative_to(folder).as_posix(), p)
        for p in globber(muster)
        if p.is_file()
    ]
    if not entries:
        raise ImportFehler(
            t("error.folder_import.keine_dateien", muster=muster, pfad=folder)
        )
    entries.sort(key=lambda e: e[0])

    for source_id, path in entries:
        title: str | None = path.stem
        date = _extract_date(pattern, path.stem)
        meta = {"dateiname": source_id}
        row = metadata.get(source_id)
        if row is not None:
            if row["titel"]:
                title = row["titel"]
            if row["datum"] is not None:
                date = row["datum"]
            meta.update(row["extra"])
        text = read_text(path, source_id)
        yield Document(
            source_id=source_id,
            title=title,
            date=date,
            text=text,
            meta=meta,
        )
