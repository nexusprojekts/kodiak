"""Tests for kodiak.importers.txt_folder and the shared folder_utils helpers.

Error identity is asserted via ``t("error.folder_import.…", …) == str(exc)`` so
the assertions hold whether or not the WP-I i18n keys have landed yet (an unknown
key renders as the ``⟪key⟫`` sentinel identically on both sides).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kodiak.i18n import t
from kodiak.importers import get_importer
from kodiak.importers.base import Document, ImportFehler, Importer
from kodiak.importers.folder_utils import _build_iso, _extract_date, _compile_date_regex
from kodiak.importers.txt_folder import TxtFolderImporter

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "txt_beispiel"


def _load(params: dict, project_dir: Path) -> list[Document]:
    return list(TxtFolderImporter().load(params, project_dir=project_dir))


# --------------------------------------------------------------------------- #
# Registry integration                                                         #
# --------------------------------------------------------------------------- #

def test_registered_under_txt_folder():
    imp = get_importer("txt_folder")
    assert isinstance(imp, TxtFolderImporter)
    assert isinstance(imp, Importer)


# --------------------------------------------------------------------------- #
# Basic load from the committed fixture directory                              #
# --------------------------------------------------------------------------- #

def test_basic_load_sorted_order_and_fields():
    docs = _load({"ordner": str(FIXTURE_DIR)}, REPO_ROOT)
    assert [d.source_id for d in docs] == ["doc_a.txt", "doc_b.txt", "doc_c.txt"]
    first = docs[0]
    assert first.source_id == "doc_a.txt"
    assert first.title == "doc_a"
    assert first.date is None
    assert first.meta == {"dateiname": "doc_a.txt"}
    assert first.text.startswith("Der kleine Garten")


def test_relative_ordner_resolves_against_project_dir():
    docs = _load({"ordner": "tests/fixtures/txt_beispiel"}, REPO_ROOT)
    assert len(docs) == 3
    assert all(d.text.strip() for d in docs)


# --------------------------------------------------------------------------- #
# datum_regex                                                                   #
# --------------------------------------------------------------------------- #

_DATE_REGEX = r"(?P<jahr>\d{4})-(?P<monat>\d{1,2})-(?P<tag>\d{1,2})"


def _write(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.write_text(text, encoding=encoding)


def test_datum_regex_happy_path(tmp_path: Path):
    _write(tmp_path / "bericht_2024-03-15.txt", "Inhalt eins")
    _write(tmp_path / "notiz_2023-1-9.txt", "Inhalt zwei")
    docs = _load({"ordner": str(tmp_path), "datum_regex": _DATE_REGEX}, tmp_path)
    by_id = {d.source_id: d for d in docs}
    assert by_id["bericht_2024-03-15.txt"].date == "2024-03-15"
    # Single-digit month/day are zero-padded.
    assert by_id["notiz_2023-1-9.txt"].date == "2023-01-09"


def test_datum_regex_non_matching_stem_yields_none(tmp_path: Path):
    _write(tmp_path / "ohne_datum.txt", "Inhalt")
    docs = _load({"ordner": str(tmp_path), "datum_regex": _DATE_REGEX}, tmp_path)
    assert docs[0].date is None


def test_invalid_datum_regex_missing_groups_raises(tmp_path: Path):
    _write(tmp_path / "a.txt", "x")
    bad = r"(?P<jahr>\d{4})-(?P<monat>\d{2})"  # missing 'tag'
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(tmp_path), "datum_regex": bad}, tmp_path)
    assert str(exc.value) == t("error.folder_import.regex_ungueltig", regex=bad)


# F10: an out-of-range calendar match is treated like a non-match (date=None),
# never an impossible ISO string like '2024-13-45'.
def test_build_iso_rejects_out_of_range_calendar():
    assert _build_iso("2024", "13", "45") is None  # month 13 / day 45
    assert _build_iso("2024", "00", "01") is None  # month 0
    assert _build_iso("2024", "02", "30") is None  # Feb 30
    assert _build_iso("2023", "02", "29") is None  # non-leap Feb 29
    # Valid dates still normalize (with zero-padding).
    assert _build_iso("2024", "2", "3") == "2024-02-03"
    assert _build_iso("2024", "02", "29") == "2024-02-29"  # leap year


def test_build_iso_rejects_non_numeric_groups():
    assert _build_iso("x", "01", "01") is None


def test_extract_date_out_of_range_stem_yields_none():
    pattern = _compile_date_regex(_DATE_REGEX)
    # Stem matches the regex but the calendar date is impossible.
    assert _extract_date(pattern, "bericht_2024-13-45") is None
    assert _extract_date(pattern, "bericht_2024-03-15") == "2024-03-15"


def test_datum_regex_out_of_range_date_yields_none_end_to_end(tmp_path: Path):
    _write(tmp_path / "bericht_2024-13-45.txt", "Inhalt")
    docs = _load({"ordner": str(tmp_path), "datum_regex": _DATE_REGEX}, tmp_path)
    assert docs[0].date is None


# --------------------------------------------------------------------------- #
# metadaten_csv                                                                 #
# --------------------------------------------------------------------------- #

def test_metadaten_csv_titel_datum_and_extra(tmp_path: Path):
    _write(tmp_path / "doc1.txt", "Text 1")
    _write(tmp_path / "doc2.txt", "Text 2")
    meta_csv = tmp_path / "meta.csv"
    meta_csv.write_text(
        "dateiname,titel,datum,quelle,kategorie\n"
        "doc1.txt,Erster Titel,2022-05-01,archiv,brief\n"
        "doc2.txt,,,,notiz\n",
        encoding="utf-8",
    )
    docs = _load(
        {"ordner": str(tmp_path), "metadaten_csv": str(meta_csv)}, tmp_path
    )
    by_id = {d.source_id: d for d in docs}
    d1 = by_id["doc1.txt"]
    assert d1.title == "Erster Titel"
    assert d1.date == "2022-05-01"
    assert d1.meta == {
        "dateiname": "doc1.txt",
        "quelle": "archiv",
        "kategorie": "brief",
    }
    d2 = by_id["doc2.txt"]
    # Empty titel/datum fall back to stem/None; extra column still applies.
    assert d2.title == "doc2"
    assert d2.date is None
    assert d2.meta == {"dateiname": "doc2.txt", "quelle": "", "kategorie": "notiz"}


def test_metadaten_csv_datum_takes_precedence_over_regex(tmp_path: Path):
    _write(tmp_path / "bericht_2024-03-15.txt", "Text")
    meta_csv = tmp_path / "meta.csv"
    meta_csv.write_text(
        "dateiname,datum\nbericht_2024-03-15.txt,2000-01-01\n", encoding="utf-8"
    )
    docs = _load(
        {
            "ordner": str(tmp_path),
            "datum_regex": _DATE_REGEX,
            "metadaten_csv": str(meta_csv),
        },
        tmp_path,
    )
    assert docs[0].date == "2000-01-01"


def test_metadaten_csv_missing_file_raises(tmp_path: Path):
    _write(tmp_path / "a.txt", "x")
    missing = tmp_path / "nope.csv"
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(tmp_path), "metadaten_csv": str(missing)}, tmp_path)
    assert str(exc.value) == t("error.folder_import.metadaten_fehlt", pfad=missing)


def test_metadaten_csv_missing_dateiname_column_raises(tmp_path: Path):
    _write(tmp_path / "a.txt", "x")
    meta_csv = tmp_path / "meta.csv"
    meta_csv.write_text("titel,datum\nEiner,2020-01-01\n", encoding="utf-8")
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(tmp_path), "metadaten_csv": str(meta_csv)}, tmp_path)
    assert str(exc.value) == t(
        "error.folder_import.metadaten_spalte_fehlt",
        datei=meta_csv,
        spalte="dateiname",
    )


def test_metadaten_csv_bad_date_raises(tmp_path: Path):
    _write(tmp_path / "a.txt", "x")
    meta_csv = tmp_path / "meta.csv"
    meta_csv.write_text("dateiname,datum\na.txt,15.03.2024\n", encoding="utf-8")
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(tmp_path), "metadaten_csv": str(meta_csv)}, tmp_path)
    assert str(exc.value) == t(
        "error.folder_import.datum_ungueltig", wert="15.03.2024", datei="a.txt"
    )


# F11: an unreadable/malformed metadaten_csv raises a localized ImportFehler
# rather than escaping as a raw pandas exception.
def test_metadaten_csv_empty_file_raises_importfehler(tmp_path: Path):
    _write(tmp_path / "a.txt", "x")
    meta_csv = tmp_path / "meta.csv"
    meta_csv.write_bytes(b"")  # 0-byte CSV -> pandas EmptyDataError
    with pytest.raises(ImportFehler):
        _load({"ordner": str(tmp_path), "metadaten_csv": str(meta_csv)}, tmp_path)


def test_metadaten_csv_malformed_raises_importfehler(tmp_path: Path):
    _write(tmp_path / "a.txt", "x")
    meta_csv = tmp_path / "meta.csv"
    # Unterminated quote -> pandas ParserError.
    meta_csv.write_text('dateiname,titel\na.txt,"unterminated\n', encoding="utf-8")
    with pytest.raises(ImportFehler):
        _load({"ordner": str(tmp_path), "metadaten_csv": str(meta_csv)}, tmp_path)


# --------------------------------------------------------------------------- #
# encoding                                                                      #
# --------------------------------------------------------------------------- #

def test_encoding_latin1(tmp_path: Path):
    path = tmp_path / "umlaut.txt"
    path.write_text("Bürofläche schön", encoding="latin-1")
    docs = _load({"ordner": str(tmp_path), "encoding": "latin-1"}, tmp_path)
    assert docs[0].text == "Bürofläche schön"


def test_utf8_bom_is_stripped(tmp_path: Path):
    # Windows editors (Notepad) commonly write UTF-8 with a BOM; the BOM is
    # markup, not document text, and must not leak into segments/exports.
    path = tmp_path / "bom.txt"
    path.write_bytes(b"\xef\xbb\xbfErster Satz.")
    docs = _load({"ordner": str(tmp_path)}, tmp_path)
    assert docs[0].text == "Erster Satz."


def test_wrong_encoding_raises_lesefehler(tmp_path: Path):
    path = tmp_path / "umlaut.txt"
    path.write_text("Bürofläche schön", encoding="utf-8")
    # Bytes 0xC3 etc. are invalid as strict ascii → decode failure.
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(tmp_path), "encoding": "ascii"}, tmp_path)
    msg = str(exc.value)
    if not msg.startswith("⟪"):  # key landed: message carries the filename
        assert "umlaut.txt" in msg


# --------------------------------------------------------------------------- #
# rekursiv                                                                      #
# --------------------------------------------------------------------------- #

def test_rekursiv_finds_nested_files(tmp_path: Path):
    _write(tmp_path / "top.txt", "top")
    sub = tmp_path / "sub"
    sub.mkdir()
    _write(sub / "nested.txt", "nested")
    docs = _load({"ordner": str(tmp_path), "rekursiv": True}, tmp_path)
    assert [d.source_id for d in docs] == ["sub/nested.txt", "top.txt"]


def test_non_recursive_ignores_nested_files(tmp_path: Path):
    _write(tmp_path / "top.txt", "top")
    sub = tmp_path / "sub"
    sub.mkdir()
    _write(sub / "nested.txt", "nested")
    docs = _load({"ordner": str(tmp_path)}, tmp_path)
    assert [d.source_id for d in docs] == ["top.txt"]


# --------------------------------------------------------------------------- #
# Folder / match errors                                                         #
# --------------------------------------------------------------------------- #

def test_missing_folder_raises(tmp_path: Path):
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": "missing"}, tmp_path)
    assert str(exc.value) == t(
        "error.folder_import.ordner_fehlt", pfad=tmp_path / "missing"
    )


def test_zero_matches_raises(tmp_path: Path):
    leer = tmp_path / "leer"
    leer.mkdir()
    with pytest.raises(ImportFehler) as exc:
        _load({"ordner": str(leer)}, tmp_path)
    assert str(exc.value) == t(
        "error.folder_import.keine_dateien", muster="*.txt", pfad=leer
    )


def test_default_ordner_is_daten_eingang(tmp_path: Path):
    # Default ``ordner`` = daten/eingang under the project dir.
    eingang = tmp_path / "daten" / "eingang"
    eingang.mkdir(parents=True)
    _write(eingang / "x.txt", "hallo")
    docs = _load({}, tmp_path)
    assert [d.source_id for d in docs] == ["x.txt"]
