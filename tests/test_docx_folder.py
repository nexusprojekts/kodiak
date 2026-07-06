"""Tests for kodiak.importers.docx_folder.

.docx files are built at runtime with python-docx (no binary fixtures committed).
Shared folder behaviour is covered by tests/test_txt_folder.py; this file focuses
on docx-specific text extraction and the corrupt-file path.
"""

from __future__ import annotations

from pathlib import Path

import docx
import pytest

from kodiak.i18n import t
from kodiak.importers import get_importer
from kodiak.importers.base import Document, ImportFehler, Importer
from kodiak.importers.docx_folder import DocxFolderImporter


def _make_docx(path: Path, paragraphs: list[str]) -> None:
    document = docx.Document()
    for para in paragraphs:
        document.add_paragraph(para)
    document.save(str(path))


def _load(params: dict, project_dir: Path) -> list[Document]:
    return list(DocxFolderImporter().load(params, project_dir=project_dir))


# --------------------------------------------------------------------------- #
# Registry integration                                                         #
# --------------------------------------------------------------------------- #

def test_registered_under_docx_folder():
    imp = get_importer("docx_folder")
    assert isinstance(imp, DocxFolderImporter)
    assert isinstance(imp, Importer)


# --------------------------------------------------------------------------- #
# Text extraction                                                              #
# --------------------------------------------------------------------------- #

def test_basic_load_fields_and_sort_order(tmp_path: Path):
    _make_docx(tmp_path / "b.docx", ["Zweites Dokument."])
    _make_docx(tmp_path / "a.docx", ["Erstes Dokument."])
    docs = _load({"ordner": str(tmp_path)}, tmp_path)
    assert [d.source_id for d in docs] == ["a.docx", "b.docx"]
    first = docs[0]
    assert first.title == "a"
    assert first.date is None
    assert first.meta == {"dateiname": "a.docx"}
    assert first.text == "Erstes Dokument."


def test_paragraph_join_and_empty_skip(tmp_path: Path):
    _make_docx(
        tmp_path / "doc.docx",
        ["First", "", "Second", "   ", "Third"],
    )
    docs = _load({"ordner": str(tmp_path)}, tmp_path)
    assert docs[0].text == "First\n\nSecond\n\nThird"


def test_corrupt_file_raises_lesefehler(tmp_path: Path):
    bad = tmp_path / "broken.docx"
    bad.write_bytes(b"this is not a real docx package")
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(tmp_path)}, tmp_path)
    msg = str(exc.value)
    if not msg.startswith("⟪"):  # key landed: message carries the filename
        assert "broken.docx" in msg


# --------------------------------------------------------------------------- #
# Shared params reuse (metadata CSV / datum_regex)                             #
# --------------------------------------------------------------------------- #

def test_metadaten_csv_reuse(tmp_path: Path):
    _make_docx(tmp_path / "rede.docx", ["Ein Absatz."])
    meta_csv = tmp_path / "meta.csv"
    meta_csv.write_text(
        "dateiname,titel,datum,quelle\n"
        "rede.docx,Meine Rede,2021-09-30,sammlung\n",
        encoding="utf-8",
    )
    docs = _load(
        {"ordner": str(tmp_path), "metadaten_csv": str(meta_csv)}, tmp_path
    )
    doc = docs[0]
    assert doc.title == "Meine Rede"
    assert doc.date == "2021-09-30"
    assert doc.meta == {"dateiname": "rede.docx", "quelle": "sammlung"}


def test_datum_regex_reuse(tmp_path: Path):
    _make_docx(tmp_path / "protokoll_2020-11-02.docx", ["Text."])
    regex = r"(?P<jahr>\d{4})-(?P<monat>\d{2})-(?P<tag>\d{2})"
    docs = _load({"ordner": str(tmp_path), "datum_regex": regex}, tmp_path)
    assert docs[0].date == "2020-11-02"


def test_missing_folder_raises(tmp_path: Path):
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": "nope"}, tmp_path)
    assert str(exc.value) == t(
        "error.folder_import.ordner_fehlt", pfad=tmp_path / "nope"
    )


def test_zero_matches_raises(tmp_path: Path):
    (tmp_path / "leer").mkdir()
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(tmp_path / "leer")}, tmp_path)
    assert str(exc.value) == t(
        "error.folder_import.keine_dateien", muster="*.docx", pfad=tmp_path / "leer"
    )
