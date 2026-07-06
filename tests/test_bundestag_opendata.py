"""Tests for kodiak.importers.bundestag_opendata.

Every test is offline: network I/O lives in the module-level ``_fetch_index`` /
``_download`` functions, which are monkeypatched (to raise or return canned
data) so nothing ever touches the network. Fixtures ``btp_beispiel.xml`` (WP 20,
sitting 100) and ``btp_beispiel_2.xml`` (WP 20, sitting 101) are copied into a
tmp project's ``daten/eingang/`` cache under the ``btp_<wp>_<sitzung>.xml`` name.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kodiak.i18n import t
from kodiak.importers import bundestag_opendata as btp
from kodiak.importers import get_importer
from kodiak.importers.base import Document, ImportFehler, Importer
from kodiak.importers.bundestag_opendata import (
    INDEX_URLS,
    BundestagOpendataImporter,
    _norm,
    _sitzung_from_url,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# cache filename -> source fixture
DEFAULT_CACHE = {
    "btp_20_100.xml": "btp_beispiel.xml",
    "btp_20_101.xml": "btp_beispiel_2.xml",
}


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #
def _seed(project_dir: Path, mapping: dict[str, str] = DEFAULT_CACHE) -> Path:
    """Populate ``project_dir/daten/eingang`` with cached fixture copies."""
    eingang = project_dir / "daten" / "eingang"
    eingang.mkdir(parents=True, exist_ok=True)
    for cache_name, fixture_name in mapping.items():
        shutil.copy(FIXTURES / fixture_name, eingang / cache_name)
    return project_dir


def _load(project_dir: Path, **params) -> list[Document]:
    params.setdefault("wahlperioden", [20])
    return list(BundestagOpendataImporter().load(params, project_dir=project_dir))


def _explode(*_args, **_kwargs):
    raise RuntimeError("boom")


def _forbidden(*_args, **_kwargs):
    raise AssertionError("network must not be touched")


def _doc_by_source(docs: list[Document], source_id: str) -> Document:
    return next(d for d in docs if d.source_id == source_id)


# --------------------------------------------------------------------------- #
# Registry integration                                                         #
# --------------------------------------------------------------------------- #
def test_registered_under_bundestag_opendata():
    imp = get_importer("bundestag_opendata")
    assert isinstance(imp, BundestagOpendataImporter)
    assert isinstance(imp, Importer)


def test_index_urls_cover_wp_19_20_21():
    assert set(INDEX_URLS) >= {19, 20, 21}
    assert all(u.startswith("https://www.bundestag.de/") for u in INDEX_URLS.values())


# --------------------------------------------------------------------------- #
# Fixture parse: counts, source_id / title / date / meta                       #
# --------------------------------------------------------------------------- #
def test_load_all_yields_five_speeches(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    # 3 from sitting 100 (the 4th rede is empty -> skipped) + 2 from sitting 101.
    assert len(docs) == 5


def test_empty_speech_is_skipped(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    # Fritz Fehlend (rede id ...400) has only a <kommentar> -> no text -> dropped.
    assert all("ID2010000400" not in d.source_id for d in docs)
    assert all(d.meta.get("redner") != "Fritz Fehlend" for d in docs)


def test_first_speech_fields(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    d = _doc_by_source(docs, "btp-20-100-ID2010000100")
    assert d.title == "Alex Muster (Fraktion A) — WP 20, Sitzung 100"
    assert d.date == "2024-05-15"
    assert d.meta == {
        "wahlperiode": 20,
        "sitzung": 100,
        "redner_id": "99000001",
        "redner": "Alex Muster",
        "fraktion": "Fraktion A",
        "rolle": None,
    }


def test_minister_title_omits_fraktion_and_keeps_rolle(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    d = _doc_by_source(docs, "btp-20-100-ID2010000300")
    assert d.title == "Chris Konzept — WP 20, Sitzung 100"
    assert d.meta["fraktion"] is None
    assert d.meta["rolle"] == "Bundesminister für Beispielangelegenheiten"


def test_dates_are_iso(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    assert {d.date for d in docs} == {"2024-05-15", "2024-06-20"}


# --------------------------------------------------------------------------- #
# Text extraction: kommentar + presidium excluded, resume works                #
# --------------------------------------------------------------------------- #
def test_kommentar_excluded_from_text(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    d = _doc_by_source(docs, "btp-20-100-ID2010000100")
    assert "Beifall" not in d.text  # <kommentar> content dropped


def test_presidium_interjection_excluded_but_lead_resumes(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    d = _doc_by_source(docs, "btp-20-100-ID2010000100")
    # The presidium <name> and its following paragraph must not appear...
    assert "denken Sie bitte an Ihre Redezeit" not in d.text
    assert "Präsidentin Petra Platzhalter" not in d.text
    # ...but the lead speaker's paragraphs before and after the switch do.
    assert "erste erfundene Absatz" in d.text
    assert "Nach der Unterbrechung" in d.text


def test_paragraphs_joined_with_blank_line(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True)
    d = _doc_by_source(docs, "btp-20-100-ID2010000100")
    # Four collected paragraphs (redner line + presidium paragraph excluded).
    assert d.text.count("\n\n") == 3


# --------------------------------------------------------------------------- #
# Filters                                                                      #
# --------------------------------------------------------------------------- #
def test_filter_fraktion(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True, fraktion="Fraktion A")
    assert sorted(d.meta["redner"] for d in docs) == ["Alex Muster", "Dana Demo"]


def test_filter_fraktion_normalizes_nbsp_and_case(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True, fraktion="fraktion a")
    assert {d.meta["redner"] for d in docs} == {"Alex Muster", "Dana Demo"}


def test_filter_von_inclusive(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True, von="2024-06-01")
    assert {d.date for d in docs} == {"2024-06-20"}
    assert len(docs) == 2


def test_filter_bis_inclusive(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True, bis="2024-05-31")
    assert {d.date for d in docs} == {"2024-05-15"}
    assert len(docs) == 3


def test_filter_von_bis_single_day(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True, von="2024-05-15", bis="2024-05-15")
    assert len(docs) == 3


def test_filter_rolle_substring_casefold(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True, rolle="bundesminister")
    assert [d.meta["redner"] for d in docs] == ["Chris Konzept"]


# --------------------------------------------------------------------------- #
# Cache-first / offline / network fallback                                     #
# --------------------------------------------------------------------------- #
def test_cache_short_circuit_when_index_and_download_fail(tmp_path, monkeypatch):
    """Network down but cache present -> proceed on cache silently (offline=False)."""
    _seed(tmp_path)
    monkeypatch.setattr(btp, "_fetch_index", _explode)
    monkeypatch.setattr(btp, "_download", _explode)
    docs = _load(tmp_path)  # offline defaults to False
    assert len(docs) == 5


def test_existing_cache_files_never_redownloaded(tmp_path, monkeypatch):
    """Index lists the sittings, but cached files exist -> _download not called."""
    _seed(tmp_path, {"btp_20_100.xml": "btp_beispiel.xml"})

    def fake_index(url):
        return ["https://www.bundestag.de/resource/blob/1/20100.xml"]

    monkeypatch.setattr(btp, "_fetch_index", fake_index)
    monkeypatch.setattr(btp, "_download", _forbidden)
    docs = _load(tmp_path)
    assert len(docs) == 3


def test_offline_never_touches_network(tmp_path, monkeypatch):
    _seed(tmp_path)
    monkeypatch.setattr(btp, "_fetch_index", _forbidden)
    monkeypatch.setattr(btp, "_download", _forbidden)
    docs = _load(tmp_path, offline=True)
    assert len(docs) == 5


def test_download_of_missing_file_populates_cache(tmp_path, monkeypatch):
    """Empty cache, index lists two sittings -> _download writes both, parse works."""

    def fake_index(url):
        return [
            "https://www.bundestag.de/resource/blob/1/20100.xml",
            "https://www.bundestag.de/resource/blob/2/20101.xml",
        ]

    def fake_download(url, dest):
        name = "btp_beispiel.xml" if url.endswith("20100.xml") else "btp_beispiel_2.xml"
        shutil.copy(FIXTURES / name, dest)

    monkeypatch.setattr(btp, "_fetch_index", fake_index)
    monkeypatch.setattr(btp, "_download", fake_download)
    docs = _load(tmp_path)
    assert len(docs) == 5
    # Files landed in the cache under the contract naming.
    eingang = tmp_path / "daten" / "eingang"
    assert (eingang / "btp_20_100.xml").exists()
    assert (eingang / "btp_20_101.xml").exists()


def test_liste_urls_override_is_used(tmp_path, monkeypatch):
    _seed(tmp_path)
    captured = {}

    def fake_index(url):
        captured["url"] = url
        return []

    monkeypatch.setattr(btp, "_fetch_index", fake_index)
    _load(tmp_path, liste_urls={"20": "https://example.test/liste-20"})
    assert captured["url"] == "https://example.test/liste-20"


def test_max_sitzungen_caps_processed_sittings(tmp_path: Path):
    docs = _load(_seed(tmp_path), offline=True, max_sitzungen=1)
    # sorted cache: btp_20_100.xml first -> only sitting 100 (3 speeches).
    assert len(docs) == 3
    assert {d.meta["sitzung"] for d in docs} == {100}


# --------------------------------------------------------------------------- #
# Error paths                                                                  #
# --------------------------------------------------------------------------- #
def test_download_failure_without_cache_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(btp, "_fetch_index", _explode)
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path)  # offline=False, empty cache
    msg = str(exc.value)
    assert "boom" in msg
    assert "daten/eingang" in msg
    assert msg == t("error.importers.btp.download_fehlgeschlagen", fehler="boom")


def test_offline_empty_cache_raises_keine_dateien(tmp_path: Path):
    (tmp_path / "daten" / "eingang").mkdir(parents=True)
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path, offline=True)
    assert str(exc.value) == t("error.importers.btp.keine_dateien")


def test_online_empty_index_raises_keine_dateien(tmp_path, monkeypatch):
    monkeypatch.setattr(btp, "_fetch_index", lambda url: [])
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path)
    assert str(exc.value) == t("error.importers.btp.keine_dateien")


def test_malformed_xml_raises(tmp_path: Path):
    eingang = tmp_path / "daten" / "eingang"
    eingang.mkdir(parents=True)
    (eingang / "btp_20_5.xml").write_text(
        "<dbtplenarprotokoll><vorspann></kaputt", encoding="utf-8"
    )
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path, offline=True)
    assert "btp_20_5.xml" in str(exc.value)


# --------------------------------------------------------------------------- #
# Parameter validation                                                         #
# --------------------------------------------------------------------------- #
def test_missing_wahlperioden_raises(tmp_path: Path):
    with pytest.raises(ImportFehler) as exc:
        list(BundestagOpendataImporter().load({}, project_dir=tmp_path))
    assert str(exc.value) == t("error.importers.btp.wahlperioden_fehlt")


def test_empty_wahlperioden_raises(tmp_path: Path):
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path, wahlperioden=[])
    assert str(exc.value) == t("error.importers.btp.wahlperioden_fehlt")


def test_wahlperioden_not_a_list_raises(tmp_path: Path):
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path, wahlperioden=20)
    assert str(exc.value) == t("error.importers.btp.wahlperioden_fehlt")


@pytest.mark.parametrize("bad", [18, 0, -1])
def test_wahlperiode_below_19_raises(tmp_path: Path, bad):
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path, wahlperioden=[bad])
    msg = str(exc.value)
    assert str(bad) in msg and "19" in msg


def test_wahlperiode_non_int_raises(tmp_path: Path):
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path, wahlperioden=["20"])
    assert str(exc.value) == t("error.importers.btp.wahlperiode_ungueltig", wert="20")


@pytest.mark.parametrize("feld,wert", [("von", "2020-13-40"), ("bis", "not-a-date"), ("von", "01.01.2020")])
def test_invalid_date_param_raises(tmp_path: Path, feld, wert):
    with pytest.raises(ImportFehler) as exc:
        _load(tmp_path, **{feld: wert}, offline=True)
    msg = str(exc.value)
    assert feld in msg and wert in msg
    assert msg == t("error.importers.btp.datum_ungueltig", feld=feld, wert=wert)


# --------------------------------------------------------------------------- #
# Pure helpers                                                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "url,wp,expected",
    [
        ("https://x/resource/blob/1/20214.xml", 20, "214"),
        ("https://x/resource/blob/1/2021.xml", 20, "21"),
        ("https://x/resource/blob/1/201.xml", 20, "1"),
        ("https://x/resource/blob/1/19003.xml", 19, "003"),
        ("https://x/resource/blob/1/sonderfall.xml", 20, "sonderfall"),
    ],
)
def test_sitzung_from_url(url, wp, expected):
    assert _sitzung_from_url(url, wp) == expected


def test_norm_collapses_nbsp_and_casefolds():
    assert _norm("Fraktion A") == _norm("  fraktion   a ")
