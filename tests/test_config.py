"""Tests for kodiak.config (models, loaders, path resolution).

Covers the M1_CONTRACT §3 test plan for the config module.
"""

from pathlib import Path

import pytest

from kodiak.config import (
    Codebuch,
    Config,
    KonfigurationsFehler,
    Variable,
    load_codebuch,
    load_config,
    project_paths,
    read_codebuch_raw,
    resolve_data_path,
    resolve_project_dir,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = REPO_ROOT / "examples"
CONFIG_YAML = EXAMPLES / "beispiel_config.yaml"
CODEBUCH_YAML = EXAMPLES / "beispiel_codebuch.yaml"


# --------------------------------------------------------------------------- #
# Valid loading
# --------------------------------------------------------------------------- #
def test_example_config_loads():
    cfg = load_config(CONFIG_YAML)
    assert isinstance(cfg, Config)
    assert cfg.projekt.name == "beispiel-homeoffice"
    assert cfg.import_.importer == "generic_csv"
    assert cfg.import_.params["datei"] == "examples/beispiel_daten.csv"
    assert cfg.segmentierung.strategie == "ganzer_text"


def test_example_config_aktive_modelle():
    cfg = load_config(CONFIG_YAML)
    aktiv = cfg.aktive_modelle()
    assert len(aktiv) == 1
    assert aktiv[0].name == "mistral-lokal"
    assert aktiv[0].provider == "ollama"


def test_example_config_defaults_present():
    # Optional blocks omitted in the example must fall back to defaults.
    cfg = load_config(CONFIG_YAML)
    assert cfg.codierung.wiederholungen == 1
    assert cfg.auswertung.zeiteinheit == "keine"
    assert cfg.relevanzfilter.aktiv is False


def test_example_codebuch_loads():
    cb = load_codebuch(CODEBUCH_YAML)
    assert isinstance(cb, Codebuch)
    assert cb.variablen_namen() == ["haltung", "fokus"]
    haltung = cb.variable("haltung")
    assert haltung.typ == "ordinal"
    assert haltung.erlaubte_werte() == [0, 1, 2]
    assert haltung.erlaubte_werte_str() == ["0", "1", "2"]
    fokus = cb.variable("fokus")
    assert fokus.typ == "nominal"
    assert fokus.erlaubte_werte() == ["produktivitaet", "soziales", "lebensqualitaet"]


def test_codebuch_nominal_shorthand():
    data = {
        "variablen": [
            {"name": "thema", "typ": "nominal", "kategorien": ["a", "b", "c"]},
        ]
    }
    cb = Codebuch.model_validate(data)
    kats = cb.variable("thema").kategorien
    assert len(kats) == 3
    for k in kats:
        assert k.wert == k.label
    assert cb.variable("thema").erlaubte_werte() == ["a", "b", "c"]


def test_variable_unknown_lookup_raises():
    cb = load_codebuch(CODEBUCH_YAML)
    with pytest.raises(KonfigurationsFehler):
        cb.variable("gibtsnicht")


# --------------------------------------------------------------------------- #
# Failure cases
# --------------------------------------------------------------------------- #
def _write(tmp_path: Path, name: str, text: str) -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_missing_modelle(tmp_path):
    text = """
projekt:
  name: x
import:
  importer: generic_csv
"""
    p = _write(tmp_path, "config.yaml", text)
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(p)
    assert "modelle" in str(ei.value)


def test_unknown_field_segmentierung(tmp_path):
    text = """
projekt:
  name: x
import:
  importer: generic_csv
modelle:
  - name: m
    provider: mock
segmentierung:
  strategiee: ganzer_text
"""
    p = _write(tmp_path, "config.yaml", text)
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(p)
    msg = str(ei.value)
    assert "Unbekanntes Feld" in msg
    assert "strategiee" in msg


def test_bad_enum_strategie(tmp_path):
    text = """
projekt:
  name: x
import:
  importer: generic_csv
modelle:
  - name: m
    provider: mock
segmentierung:
  strategie: satzweise
"""
    p = _write(tmp_path, "config.yaml", text)
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(p)
    msg = str(ei.value)
    assert "ganzer_text" in msg
    assert "absaetze" in msg


def test_regex_without_pattern(tmp_path):
    text = """
projekt:
  name: x
import:
  importer: generic_csv
modelle:
  - name: m
    provider: mock
segmentierung:
  strategie: regex
"""
    p = _write(tmp_path, "config.yaml", text)
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(p)
    msg = str(ei.value)
    assert "regex" in msg
    assert "Trennmuster" in msg


def test_ordinal_non_int_wert(tmp_path):
    text = """
variablen:
  - name: haltung
    typ: ordinal
    kategorien:
      - wert: hoch
        label: hoch
"""
    p = _write(tmp_path, "codebuch.yaml", text)
    with pytest.raises(KonfigurationsFehler) as ei:
        load_codebuch(p)
    msg = str(ei.value)
    assert "ordinal" in msg
    assert "ganze Zahl" in msg


def test_modell_id_required_non_mock(tmp_path):
    text = """
projekt:
  name: x
import:
  importer: generic_csv
modelle:
  - name: m
    provider: ollama
"""
    p = _write(tmp_path, "config.yaml", text)
    with pytest.raises(KonfigurationsFehler):
        load_config(p)


def test_nominal_int_wert_coerced_to_str():
    data = {
        "variablen": [
            {
                "name": "x",
                "typ": "nominal",
                "kategorien": [{"wert": 1, "label": "eins"}],
            }
        ]
    }
    cb = Codebuch.model_validate(data)
    assert cb.variable("x").erlaubte_werte() == ["1"]


# --------------------------------------------------------------------------- #
# read_codebuch_raw
# --------------------------------------------------------------------------- #
def test_read_codebuch_raw_verbatim():
    raw = read_codebuch_raw(CODEBUCH_YAML)
    assert raw == CODEBUCH_YAML.read_text(encoding="utf-8")
    # stability: hashing the same text twice is identical
    assert read_codebuch_raw(CODEBUCH_YAML) == raw


# --------------------------------------------------------------------------- #
# Path resolution
# --------------------------------------------------------------------------- #
def test_resolve_project_dir_bare_name(tmp_path):
    got = resolve_project_dir("beispiel", cwd=tmp_path)
    assert got == tmp_path / "projekte" / "beispiel"


def test_resolve_project_dir_existing_dir(tmp_path):
    d = tmp_path / "meinprojekt"
    d.mkdir()
    got = resolve_project_dir(str(d), cwd=tmp_path)
    assert got == d


def test_resolve_project_dir_with_separator(tmp_path):
    got = resolve_project_dir("sub/dir", cwd=tmp_path)
    assert got == Path("sub/dir")


def test_project_paths_layout(tmp_path):
    pp = project_paths(tmp_path)
    assert pp.config_yaml == tmp_path / "config.yaml"
    assert pp.codebuch_yaml == tmp_path / "codebuch.yaml"
    assert pp.db == tmp_path / "projekt.db"
    assert pp.eingang == tmp_path / "daten" / "eingang"
    assert pp.extern == tmp_path / "daten" / "extern"
    assert pp.ergebnisse == tmp_path / "ergebnisse"
    assert pp.log == tmp_path / "ergebnisse" / "log"


def test_resolve_data_path_from_cwd(tmp_path):
    # cwd = repo root -> examples/beispiel_daten.csv resolves there, not in tmp.
    got = resolve_data_path("examples/beispiel_daten.csv", tmp_path, cwd=REPO_ROOT)
    assert got == REPO_ROOT / "examples" / "beispiel_daten.csv"
    assert got.exists()


def test_resolve_data_path_from_project_dir(tmp_path):
    daten = tmp_path / "daten" / "eingang"
    daten.mkdir(parents=True)
    f = daten / "korpus.csv"
    f.write_text("x", encoding="utf-8")
    got = resolve_data_path("daten/eingang/korpus.csv", tmp_path, cwd=tmp_path.parent)
    assert got == f


def test_resolve_data_path_absolute(tmp_path):
    f = tmp_path / "abs.csv"
    f.write_text("x", encoding="utf-8")
    got = resolve_data_path(str(f), tmp_path, cwd=tmp_path)
    assert got == f


def test_resolve_data_path_missing_names_both(tmp_path):
    with pytest.raises(KonfigurationsFehler) as ei:
        resolve_data_path("fehlt.csv", tmp_path, cwd=tmp_path.parent)
    msg = str(ei.value)
    assert str(tmp_path.parent / "fehlt.csv") in msg
    assert str(tmp_path / "fehlt.csv") in msg
