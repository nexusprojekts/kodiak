"""CSV importer: one row = one document, column mapping from config.

Reads a delimited CSV where each row becomes a :class:`Document`. The mapping of
CSV columns to document fields is supplied entirely via config (``params``) so
nothing project-specific is hardcoded. Dates are optional: if no ``datum`` column
is mapped, every ``Document.date`` is ``None`` and stays ``None`` end-to-end.

See docs/PROJEKTPLAN.md §8.1 and docs/dev/M1_CONTRACT.md §1.4.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from kodiak.config import resolve_data_path
from kodiak.importers.base import Document, ImportFehler, register_importer


# Accepted raw date formats, tried in order; parsed result is emitted as ISO
# ``YYYY-MM-DD``. Anything unparseable yields ``None`` (dates are optional).
_DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%Y")


def _normalize_date(raw: str | None) -> str | None:
    """Normalize a raw date string to ISO ``YYYY-MM-DD`` or ``None``.

    Empty/whitespace input yields ``None``. Common German and ISO forms are
    recognized; anything unparseable also yields ``None`` (never raises, because
    dates are optional and must not abort an import).
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


@register_importer("generic_csv")
class GenericCsvImporter:
    """Importer turning each CSV row into a :class:`Document` via a column map."""

    def _validate_params(self, params: dict) -> tuple[str, dict[str, Any]]:
        """Validate ``params`` and return ``(datei, spalten)`` with German errors."""
        if not isinstance(params, dict):
            raise ImportFehler(
                "generic_csv: 'params' muss ein Mapping mit 'datei' und 'spalten' sein."
            )
        datei = params.get("datei")
        if not datei or not isinstance(datei, str):
            raise ImportFehler(
                "generic_csv: Pflichtfeld 'datei' (Pfad zur CSV-Datei) fehlt oder ist ungültig."
            )
        spalten = params.get("spalten")
        if not isinstance(spalten, dict):
            raise ImportFehler(
                "generic_csv: Pflichtfeld 'spalten' (Spaltenzuordnung) fehlt oder ist kein Mapping."
            )
        for pflicht in ("id", "text"):
            wert = spalten.get(pflicht)
            if not wert or not isinstance(wert, str):
                raise ImportFehler(
                    f"generic_csv: Spaltenzuordnung 'spalten.{pflicht}' ist erforderlich "
                    f"und muss ein Spaltenname sein."
                )
        datum = spalten.get("datum")
        if datum is not None and not isinstance(datum, str):
            raise ImportFehler(
                "generic_csv: 'spalten.datum' muss ein Spaltenname (String) oder weggelassen sein."
            )
        meta = spalten.get("meta", [])
        if meta is None:
            meta = []
        if not isinstance(meta, list) or not all(isinstance(m, str) for m in meta):
            raise ImportFehler(
                "generic_csv: 'spalten.meta' muss eine Liste von Spaltennamen sein."
            )
        norm = {
            "id": spalten["id"],
            "text": spalten["text"],
            "datum": datum,
            "meta": meta,
        }
        return datei, norm

    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
        """Yield one :class:`Document` per non-empty CSV row (rows with empty
        text are skipped). Raises :class:`ImportFehler` on bad params, a missing
        file, or a mapped column that is absent from the CSV header.
        """
        datei, spalten = self._validate_params(params)
        path = resolve_data_path(datei, project_dir)
        try:
            frame = pd.read_csv(
                path, dtype=str, keep_default_na=False, encoding="utf-8"
            )
        except FileNotFoundError as exc:
            raise ImportFehler(f"generic_csv: CSV-Datei nicht gefunden: {path}.") from exc
        except (OSError, ValueError, pd.errors.ParserError) as exc:
            raise ImportFehler(
                f"generic_csv: CSV-Datei '{path}' konnte nicht gelesen werden: {exc}."
            ) from exc

        vorhandene = set(frame.columns)
        benoetigt = [spalten["id"], spalten["text"]]
        if spalten["datum"] is not None:
            benoetigt.append(spalten["datum"])
        benoetigt.extend(spalten["meta"])
        fehlend = [c for c in benoetigt if c not in vorhandene]
        if fehlend:
            raise ImportFehler(
                f"generic_csv: Spalte(n) {', '.join(repr(c) for c in fehlend)} fehlen in "
                f"'{path}'. Vorhandene Spalten: {', '.join(frame.columns)}."
            )

        id_col = spalten["id"]
        text_col = spalten["text"]
        datum_col = spalten["datum"]
        meta_cols = spalten["meta"]

        for row in frame.to_dict(orient="records"):
            text = row[text_col]
            if text is None or not str(text).strip():
                # Skip empty/whitespace-only documents; they carry no signal.
                continue
            source_id = str(row[id_col])
            date = _normalize_date(row[datum_col]) if datum_col is not None else None
            meta = {col: row[col] for col in meta_cols}
            yield Document(
                source_id=source_id,
                title=None,
                date=date,
                text=str(text),
                meta=meta,
            )
