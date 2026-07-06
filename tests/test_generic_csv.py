"""Tests for kodiak.importers.generic_csv: column mapping, dates, edge cases."""

from __future__ import annotations

from pathlib import Path

import pytest

from kodiak.importers import get_importer
from kodiak.importers.base import Document, ImportFehler, Importer
from kodiak.importers.generic_csv import GenericCsvImporter, _normalize_date

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_CSV = REPO_ROOT / "examples" / "beispiel_daten.csv"

# Column mapping as shipped in examples/beispiel_config.yaml.
EXAMPLE_SPALTEN = {"id": "id", "text": "text", "datum": "datum", "meta": ["quelle"]}


def _params(**spalten_overrides):
    spalten = dict(EXAMPLE_SPALTEN)
    spalten.update(spalten_overrides)
    return {"datei": str(EXAMPLE_CSV), "spalten": spalten}


def _load(**spalten_overrides) -> list[Document]:
    imp = GenericCsvImporter()
    return list(imp.load(_params(**spalten_overrides), project_dir=REPO_ROOT))


# --------------------------------------------------------------------------- #
# Registry integration                                                         #
# --------------------------------------------------------------------------- #

def test_registered_under_generic_csv():
    imp = get_importer("generic_csv")
    assert isinstance(imp, GenericCsvImporter)
    # Satisfies the runtime-checkable Importer protocol.
    assert isinstance(imp, Importer)


# --------------------------------------------------------------------------- #
# Loading the shipped example                                                  #
# --------------------------------------------------------------------------- #

def test_load_example_yields_20_documents():
    docs = _load()
    assert len(docs) == 20


def test_load_example_first_row_fields():
    docs = _load()
    first = docs[0]
    assert first.source_id == "1"
    assert first.date == "2024-01-10"
    assert first.meta == {"quelle": "forum"}
    assert first.title is None
    assert first.text.startswith("Homeoffice hat mein Leben")


def test_load_example_source_id_is_str():
    docs = _load()
    assert all(isinstance(d.source_id, str) for d in docs)


def test_load_example_all_texts_non_empty():
    docs = _load()
    assert all(d.text and d.text.strip() for d in docs)


def test_load_example_meta_only_mapped_columns():
    docs = _load()
    # Only the mapped 'quelle' column ends up in meta.
    assert all(set(d.meta.keys()) == {"quelle"} for d in docs)
    assert all(d.meta["quelle"] in {"forum", "kommentar"} for d in docs)


def test_load_example_dates_are_iso():
    docs = _load()
    for d in docs:
        assert d.date is not None
        # ISO YYYY-MM-DD shape.
        assert len(d.date) == 10 and d.date[4] == "-" and d.date[7] == "-"


# --------------------------------------------------------------------------- #
# Date is optional (AC#8)                                                       #
# --------------------------------------------------------------------------- #

def test_no_datum_mapping_yields_none_dates():
    imp = GenericCsvImporter()
    params = {
        "datei": str(EXAMPLE_CSV),
        "spalten": {"id": "id", "text": "text", "meta": ["quelle"]},
    }
    docs = list(imp.load(params, project_dir=REPO_ROOT))
    assert len(docs) == 20
    assert all(d.date is None for d in docs)


def test_datum_explicit_none_yields_none_dates():
    docs = _load(datum=None)
    assert all(d.date is None for d in docs)


# --------------------------------------------------------------------------- #
# _normalize_date                                                              #
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2024-01-10", "2024-01-10"),
        ("10.01.2024", "2024-01-10"),
        ("2024/01/10", "2024-01-10"),
        ("31.12.2020", "2020-12-31"),
        ("", None),
        ("   ", None),
        (None, None),
        ("kein datum", None),
        ("2024-13-40", None),
    ],
)
def test_normalize_date(raw, expected):
    assert _normalize_date(raw) == expected


# --------------------------------------------------------------------------- #
# meta defaults and shapes                                                      #
# --------------------------------------------------------------------------- #

def test_meta_missing_defaults_to_empty(tmp_path: Path):
    csv = tmp_path / "d.csv"
    csv.write_text("id,text\n1,Hallo Welt\n", encoding="utf-8")
    imp = GenericCsvImporter()
    params = {"datei": str(csv), "spalten": {"id": "id", "text": "text"}}
    docs = list(imp.load(params, project_dir=tmp_path))
    assert len(docs) == 1
    assert docs[0].meta == {}


def test_multiple_meta_columns(tmp_path: Path):
    csv = tmp_path / "d.csv"
    csv.write_text("id,text,a,b\n1,Hallo,x,y\n", encoding="utf-8")
    imp = GenericCsvImporter()
    params = {"datei": str(csv), "spalten": {"id": "id", "text": "text", "meta": ["a", "b"]}}
    docs = list(imp.load(params, project_dir=tmp_path))
    assert docs[0].meta == {"a": "x", "b": "y"}


# --------------------------------------------------------------------------- #
# Empty-text rows are skipped                                                   #
# --------------------------------------------------------------------------- #

def test_empty_and_whitespace_text_rows_skipped(tmp_path: Path):
    csv = tmp_path / "d.csv"
    csv.write_text(
        'id,text\n1,Erster\n2,\n3,"   "\n4,Vierter\n', encoding="utf-8"
    )
    imp = GenericCsvImporter()
    params = {"datei": str(csv), "spalten": {"id": "id", "text": "text"}}
    docs = list(imp.load(params, project_dir=tmp_path))
    assert [d.source_id for d in docs] == ["1", "4"]


def test_numeric_looking_and_na_ids_preserved_as_str(tmp_path: Path):
    csv = tmp_path / "d.csv"
    csv.write_text("id,text\nNA,Hallo\n007,Welt\n", encoding="utf-8")
    imp = GenericCsvImporter()
    params = {"datei": str(csv), "spalten": {"id": "id", "text": "text"}}
    docs = list(imp.load(params, project_dir=tmp_path))
    # keep_default_na=False keeps "NA" literal; leading zeros preserved.
    assert [d.source_id for d in docs] == ["NA", "007"]


def test_utf8_umlauts_roundtrip(tmp_path: Path):
    csv = tmp_path / "d.csv"
    csv.write_text("id,text\n1,Bürofläche schön\n", encoding="utf-8")
    imp = GenericCsvImporter()
    params = {"datei": str(csv), "spalten": {"id": "id", "text": "text"}}
    docs = list(imp.load(params, project_dir=tmp_path))
    assert docs[0].text == "Bürofläche schön"


# --------------------------------------------------------------------------- #
# Parameter and file validation (localized ImportFehler; EN by default)        #
# --------------------------------------------------------------------------- #

def test_missing_datei_raises():
    imp = GenericCsvImporter()
    with pytest.raises(ImportFehler) as exc:
        list(imp.load({"spalten": EXAMPLE_SPALTEN}, project_dir=REPO_ROOT))
    assert "datei" in str(exc.value)


def test_missing_spalten_raises():
    imp = GenericCsvImporter()
    with pytest.raises(ImportFehler) as exc:
        list(imp.load({"datei": str(EXAMPLE_CSV)}, project_dir=REPO_ROOT))
    assert "spalten" in str(exc.value)


def test_missing_id_mapping_raises():
    imp = GenericCsvImporter()
    params = {"datei": str(EXAMPLE_CSV), "spalten": {"text": "text"}}
    with pytest.raises(ImportFehler) as exc:
        list(imp.load(params, project_dir=REPO_ROOT))
    assert "id" in str(exc.value)


def test_missing_text_mapping_raises():
    imp = GenericCsvImporter()
    params = {"datei": str(EXAMPLE_CSV), "spalten": {"id": "id"}}
    with pytest.raises(ImportFehler) as exc:
        list(imp.load(params, project_dir=REPO_ROOT))
    assert "text" in str(exc.value)


def test_meta_not_a_list_raises():
    imp = GenericCsvImporter()
    params = {"datei": str(EXAMPLE_CSV), "spalten": {"id": "id", "text": "text", "meta": "quelle"}}
    with pytest.raises(ImportFehler) as exc:
        list(imp.load(params, project_dir=REPO_ROOT))
    assert "meta" in str(exc.value)


def test_mapped_column_absent_from_header_raises(tmp_path: Path):
    csv = tmp_path / "d.csv"
    csv.write_text("id,text\n1,Hallo\n", encoding="utf-8")
    imp = GenericCsvImporter()
    params = {"datei": str(csv), "spalten": {"id": "id", "text": "text", "meta": ["fehlt"]}}
    with pytest.raises(ImportFehler) as exc:
        list(imp.load(params, project_dir=tmp_path))
    assert "fehlt" in str(exc.value)


def test_missing_file_raises(tmp_path: Path):
    imp = GenericCsvImporter()
    params = {"datei": str(tmp_path / "nope.csv"), "spalten": {"id": "id", "text": "text"}}
    with pytest.raises(ImportFehler) as exc:
        list(imp.load(params, project_dir=tmp_path))
    msg = str(exc.value)
    assert "nope.csv" in msg
    # Message is localized (EN by default in tests): distinct from the German text.
    assert "not found" in msg
