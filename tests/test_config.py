"""Tests for kodiak.config (models, loaders, dumpers, path resolution).

Covers the M1_CONTRACT §3 and M2_CONTRACT §7 test plan for the config module.
Tests run with the default language (English); the one language-switch test
resets the language via the autouse fixture below so state never leaks.
"""

from pathlib import Path

import pytest

from kodiak.config import (
    RELEVANZ_VARIABLE,
    Codebuch,
    Config,
    KonfigurationsFehler,
    Variable,
    codebuch_from_yaml,
    config_from_yaml,
    dump_codebuch_yaml,
    dump_config_yaml,
    init_project,
    load_codebuch,
    load_config,
    permute_codebuch,
    project_paths,
    read_codebuch_raw,
    resolve_data_path,
    resolve_project_dir,
    save_codebuch,
    save_config,
)
from kodiak.i18n import set_language, t

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = REPO_ROOT / "examples"
CONFIG_YAML = EXAMPLES / "beispiel_config.yaml"
CODEBUCH_YAML = EXAMPLES / "beispiel_codebuch.yaml"


@pytest.fixture(autouse=True)
def _reset_language():
    """Guarantee every test starts and ends in the default language (English)."""
    set_language("en")
    yield
    set_language("en")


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
    # M4 (contract §1.11): the example sets zeiteinheit explicitly to "monat".
    assert cfg.auswertung.zeiteinheit == "monat"
    assert cfg.relevanzfilter.aktiv is False


# --------------------------------------------------------------------------- #
# StabilitaetConfig (M5, plan §8.9)
# --------------------------------------------------------------------------- #
def test_stabilitaet_defaults():
    cfg = config_from_yaml("projekt:\n  name: x\n")
    assert cfg.stabilitaet.paraphrasen == 5
    assert cfg.stabilitaet.subsample_n == 30


def test_stabilitaet_custom_values():
    cfg = config_from_yaml(
        "projekt:\n  name: x\nstabilitaet:\n  paraphrasen: 8\n  subsample_n: 12\n"
    )
    assert cfg.stabilitaet.paraphrasen == 8
    assert cfg.stabilitaet.subsample_n == 12


def test_stabilitaet_bounds_and_extra_forbidden():
    base = "projekt:\n  name: x\n"
    for text in (
        base + "stabilitaet:\n  paraphrasen: 0\n",   # ge=1 violated
        base + "stabilitaet:\n  subsample_n: 1\n",    # ge=2 violated
        base + "stabilitaet:\n  foo: 1\n",            # extra="forbid"
    ):
        with pytest.raises(KonfigurationsFehler):
            config_from_yaml(text)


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


def test_import_and_modelle_optional(tmp_path):
    # M2 §2.2: import_ and modelle are optional so wizard-resumable configs load.
    text = """
projekt:
  name: x
"""
    p = _write(tmp_path, "config.yaml", text)
    cfg = load_config(p)
    assert cfg.import_ is None
    assert cfg.modelle == []
    assert cfg.aktive_modelle() == []


def test_modelle_omitted_defaults_to_empty(tmp_path):
    # Only import present, modelle omitted -> loads with an empty model list.
    text = """
projekt:
  name: x
import:
  importer: generic_csv
"""
    p = _write(tmp_path, "config.yaml", text)
    cfg = load_config(p)
    assert cfg.modelle == []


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
    assert "Unknown field" in msg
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
    assert "split pattern" in msg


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
    assert "integer" in msg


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


# --------------------------------------------------------------------------- #
# sprache field (M2 §2.1)
# --------------------------------------------------------------------------- #
def test_sprache_default_is_en(tmp_path):
    text = """
projekt:
  name: x
"""
    cfg = load_config(_write(tmp_path, "config.yaml", text))
    assert cfg.sprache == "en"


def test_sprache_accepts_de(tmp_path):
    text = """
sprache: de
projekt:
  name: x
"""
    cfg = load_config(_write(tmp_path, "config.yaml", text))
    assert cfg.sprache == "de"


def test_sprache_rejects_other(tmp_path):
    text = """
sprache: fr
projekt:
  name: x
"""
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(_write(tmp_path, "config.yaml", text))
    assert "sprache" in str(ei.value)


def test_example_config_sprache_en():
    assert load_config(CONFIG_YAML).sprache == "en"


# --------------------------------------------------------------------------- #
# stichprobe_min_n (M3 §3.1) — un-rejects the plan-§6.1 key
# --------------------------------------------------------------------------- #
def test_stichprobe_min_n_default_is_zero(tmp_path):
    text = """
projekt:
  name: x
"""
    cfg = load_config(_write(tmp_path, "config.yaml", text))
    assert cfg.pruefung.stichprobe_min_n == 0


def test_stichprobe_min_n_loads_from_yaml(tmp_path):
    # In M2 this key was rejected by extra="forbid"; M3 accepts it.
    text = """
projekt:
  name: x
pruefung:
  stichprobe_prozent: 10
  stichprobe_min_n: 250
"""
    cfg = load_config(_write(tmp_path, "config.yaml", text))
    assert cfg.pruefung.stichprobe_min_n == 250


def test_stichprobe_min_n_negative_raises(tmp_path):
    text = """
projekt:
  name: x
pruefung:
  stichprobe_min_n: -1
"""
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(_write(tmp_path, "config.yaml", text))
    # Compare against t(...) computed here (never a literal): the catalog key is
    # landed by the I18N agent in parallel; the message is prefixed with the
    # "Error in <file>:" wrapper, so match on containment (this file's convention).
    assert t("error.config.stichprobe_min_n") in str(ei.value)


def test_example_config_stichprobe_min_n():
    # The shipped example keeps the sample size at 5 (20 segments × 25%).
    assert load_config(CONFIG_YAML).pruefung.stichprobe_min_n == 5


# --------------------------------------------------------------------------- #
# F13 — pruefung.stichprobe_prozent range (0..100), mirroring gefiltert_prozent
# --------------------------------------------------------------------------- #
def test_stichprobe_prozent_bounds_inclusive(tmp_path):
    # 0 must stay valid: it is the documented "nur Dissens prüfen" workflow.
    for val in (0, 25, 100):
        text = f"projekt:\n  name: x\npruefung:\n  stichprobe_prozent: {val}\n"
        cfg = load_config(_write(tmp_path, "config.yaml", text))
        assert cfg.pruefung.stichprobe_prozent == float(val)


def test_stichprobe_prozent_above_hundred_rejected(tmp_path):
    text = "projekt:\n  name: x\npruefung:\n  stichprobe_prozent: 120\n"
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(_write(tmp_path, "config.yaml", text))
    assert t("error.config.stichprobe_prozent") in str(ei.value)


def test_stichprobe_prozent_below_zero_rejected(tmp_path):
    text = "projekt:\n  name: x\npruefung:\n  stichprobe_prozent: -5\n"
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(_write(tmp_path, "config.yaml", text))
    assert t("error.config.stichprobe_prozent") in str(ei.value)


# --------------------------------------------------------------------------- #
# permute_codebuch (M3 §3.2) — category-order test / position-bias diagnostic
# --------------------------------------------------------------------------- #
def test_permute_codebuch_deterministic():
    cb = load_codebuch(CODEBUCH_YAML)
    a = permute_codebuch(cb, seed=42)
    b = permute_codebuch(cb, seed=42)
    assert a.variable("fokus").erlaubte_werte() == b.variable("fokus").erlaubte_werte()


def test_permute_codebuch_ordinal_untouched():
    cb = load_codebuch(CODEBUCH_YAML)
    permuted = permute_codebuch(cb, seed=7)
    # haltung is ordinal -> order stays fixed (its order is meaningful).
    assert permuted.variable("haltung").erlaubte_werte() == cb.variable("haltung").erlaubte_werte()


def test_permute_codebuch_nominal_differs():
    cb = load_codebuch(CODEBUCH_YAML)
    original = cb.variable("fokus").erlaubte_werte()
    # Try several seeds: the permutation must always differ from the original.
    for seed in range(20):
        permuted = permute_codebuch(cb, seed=seed).variable("fokus").erlaubte_werte()
        assert permuted != original
        assert sorted(permuted) == sorted(original)  # same set, only reordered


def test_permute_codebuch_input_unmodified():
    cb = load_codebuch(CODEBUCH_YAML)
    before = cb.variable("fokus").erlaubte_werte()
    permute_codebuch(cb, seed=3)
    assert cb.variable("fokus").erlaubte_werte() == before


def test_permute_codebuch_roundtrips_through_yaml():
    cb = load_codebuch(CODEBUCH_YAML)
    permuted = permute_codebuch(cb, seed=99)
    reparsed = codebuch_from_yaml(dump_codebuch_yaml(permuted))
    assert reparsed == permuted
    assert reparsed.variable("fokus").erlaubte_werte() == permuted.variable("fokus").erlaubte_werte()


def test_permute_codebuch_rotate_fallback_guarantees_change():
    # Two-category nominal variable: whenever the shuffle reproduces the original
    # order, the left-rotation fallback must still yield a different order.
    cb = Codebuch.model_validate(
        {"variablen": [{"name": "bin", "typ": "nominal", "kategorien": ["ja", "nein"]}]}
    )
    original = cb.variable("bin").erlaubte_werte()
    for seed in range(50):
        permuted = permute_codebuch(cb, seed=seed).variable("bin").erlaubte_werte()
        assert permuted != original


# --------------------------------------------------------------------------- #
# YAML round-trips (M2 §2.3)
# --------------------------------------------------------------------------- #
MAXIMAL_CONFIG_YAML = """
sprache: de
projekt:
  name: max
  beschreibung: Alle Abschnitte gesetzt
import:
  importer: generic_csv
  params:
    datei: examples/beispiel_daten.csv
    spalten: {id: id, text: text, datum: datum, meta: [quelle]}
segmentierung:
  strategie: regex
  min_zeichen: 150
  regex: PARA
relevanzfilter:
  aktiv: true
  methode: beides
  schlagwoerter: [homeoffice, remote]
  modell: mistral-lokal
modelle:
  - name: mistral-lokal
    provider: ollama
    modell_id: mistral-small
    base_url: http://localhost:11434
    key_env: OLLAMA_KEY
    temperature: 0.2
    max_parallel: 8
    max_tokens: 512
    preis_prompt_eur_pro_1k: 0.001
    preis_completion_eur_pro_1k: 0.002
    aktiv: true
  - name: uni-modell
    provider: openai_compatible
    modell_id: llama-3.3-70b
    base_url: https://ki.example-uni.de/api/v1
    key_env: UNI_API_KEY
    temperature: 0.0
    max_parallel: 4
    max_tokens: 1024
    preis_prompt_eur_pro_1k: 0.01
    preis_completion_eur_pro_1k: 0.03
    aktiv: false
codierung:
  wiederholungen: 2
  dokument_kontext: true
  kostenlimit_eur: 5.0
pruefung:
  stichprobe_prozent: 20
  stichprobe_min_n: 3
  dissens_faelle_einschliessen: true
  blind: false
auswertung:
  zeiteinheit: monat
  datumsfeld: datum
  externe_reihen:
    - datei: examples/arbeitslosigkeit.csv
      name: Arbeitslosigkeit
"""


def test_config_roundtrip_maximal():
    cfg = config_from_yaml(MAXIMAL_CONFIG_YAML)
    assert config_from_yaml(dump_config_yaml(cfg)) == cfg


def test_config_roundtrip_example():
    cfg = load_config(CONFIG_YAML)
    assert config_from_yaml(dump_config_yaml(cfg)) == cfg


def test_config_roundtrip_minimal():
    cfg = config_from_yaml("projekt:\n  name: mini\n")
    assert config_from_yaml(dump_config_yaml(cfg)) == cfg


def test_codebuch_roundtrip_example():
    cb = load_codebuch(CODEBUCH_YAML)
    assert codebuch_from_yaml(dump_codebuch_yaml(cb)) == cb


def test_config_from_yaml_dateiname_in_error():
    with pytest.raises(KonfigurationsFehler) as ei:
        config_from_yaml("projekt: {}\n", dateiname="mein.yaml")
    assert "mein.yaml" in str(ei.value)


# --------------------------------------------------------------------------- #
# save_config / save_codebuch file round-trips (M2 §2.3)
# --------------------------------------------------------------------------- #
def test_save_config_file_roundtrip(tmp_path):
    cfg = config_from_yaml(MAXIMAL_CONFIG_YAML)
    p = tmp_path / "config.yaml"
    save_config(cfg, p)
    assert p.read_text(encoding="utf-8")  # non-empty, UTF-8
    assert load_config(p) == cfg


def test_save_codebuch_file_roundtrip(tmp_path):
    cb = load_codebuch(CODEBUCH_YAML)
    p = tmp_path / "codebuch.yaml"
    save_codebuch(cb, p)
    assert load_codebuch(p) == cb


# --------------------------------------------------------------------------- #
# init_project (M2 §2.3)
# --------------------------------------------------------------------------- #
def test_init_project_creates_full_tree(tmp_path):
    paths = init_project("neu", cwd=tmp_path)
    assert paths.root == tmp_path / "projekte" / "neu"
    assert paths.root.is_dir()
    assert paths.eingang.is_dir()
    assert paths.extern.is_dir()
    assert paths.ergebnisse.is_dir()
    assert paths.log.is_dir()
    # creates NO files
    assert not paths.config_yaml.exists()
    assert not paths.codebuch_yaml.exists()
    assert not paths.db.exists()


def test_init_project_idempotent_on_empty(tmp_path):
    first = init_project("neu", cwd=tmp_path)
    second = init_project("neu", cwd=tmp_path)  # bare dirs, no config.yaml
    assert first == second
    assert second.eingang.is_dir()


def test_init_project_raises_on_existing_config(tmp_path):
    paths = init_project("neu", cwd=tmp_path)
    paths.config_yaml.write_text("projekt:\n  name: x\n", encoding="utf-8")
    with pytest.raises(KonfigurationsFehler):
        init_project("neu", cwd=tmp_path)


# --------------------------------------------------------------------------- #
# Localized error messages (M2 §0/§7)
# --------------------------------------------------------------------------- #
def test_error_language_default_en_and_switch_de():
    # regex strategy without a pattern -> custom validator ValueError.
    bad = (
        "projekt:\n  name: x\n"
        "segmentierung:\n  strategie: regex\n"
    )
    # Default language is English.
    with pytest.raises(KonfigurationsFehler) as ei_en:
        config_from_yaml(bad)
    assert "split pattern" in str(ei_en.value)

    set_language("de")
    with pytest.raises(KonfigurationsFehler) as ei_de:
        config_from_yaml(bad)
    assert "Trennmuster" in str(ei_de.value)
    # (autouse fixture restores English afterwards)


# --------------------------------------------------------------------------- #
# M4 §1.1 — RELEVANZ_VARIABLE constant
# --------------------------------------------------------------------------- #
def test_relevanz_variable_constant():
    assert RELEVANZ_VARIABLE == "_relevanz"


# --------------------------------------------------------------------------- #
# M4 §1.1 — pruefung.gefiltert_* (filter validation sample)
# --------------------------------------------------------------------------- #
def test_gefiltert_defaults(tmp_path):
    cfg = load_config(_write(tmp_path, "config.yaml", "projekt:\n  name: x\n"))
    assert cfg.pruefung.gefiltert_prozent == 5.0
    assert cfg.pruefung.gefiltert_min_n == 30


def test_gefiltert_prozent_bounds_inclusive(tmp_path):
    for val in (0, 100):
        text = f"projekt:\n  name: x\npruefung:\n  gefiltert_prozent: {val}\n"
        cfg = load_config(_write(tmp_path, "config.yaml", text))
        assert cfg.pruefung.gefiltert_prozent == float(val)


def test_gefiltert_prozent_below_zero_rejected(tmp_path):
    text = "projekt:\n  name: x\npruefung:\n  gefiltert_prozent: -1\n"
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(_write(tmp_path, "config.yaml", text))
    assert t("error.config.gefiltert_prozent") in str(ei.value)


def test_gefiltert_prozent_above_hundred_rejected(tmp_path):
    text = "projekt:\n  name: x\npruefung:\n  gefiltert_prozent: 101\n"
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(_write(tmp_path, "config.yaml", text))
    assert t("error.config.gefiltert_prozent") in str(ei.value)


def test_gefiltert_min_n_negative_rejected(tmp_path):
    text = "projekt:\n  name: x\npruefung:\n  gefiltert_min_n: -1\n"
    with pytest.raises(KonfigurationsFehler) as ei:
        load_config(_write(tmp_path, "config.yaml", text))
    assert t("error.config.gefiltert_min_n") in str(ei.value)


# --------------------------------------------------------------------------- #
# M4 §1.1 — ModellConfig.seed
# --------------------------------------------------------------------------- #
def _model_config(tmp_path, extra: str = "") -> Config:
    text = (
        "projekt:\n  name: x\n"
        "import:\n  importer: generic_csv\n"
        "modelle:\n  - name: m\n    provider: mock\n" + extra
    )
    return load_config(_write(tmp_path, "config.yaml", text))


def test_modell_seed_default_is_42(tmp_path):
    cfg = _model_config(tmp_path)
    assert cfg.modelle[0].seed == 42


def test_modell_seed_null_accepted(tmp_path):
    cfg = _model_config(tmp_path, extra="    seed: null\n")
    assert cfg.modelle[0].seed is None


def test_modell_seed_custom_value(tmp_path):
    cfg = _model_config(tmp_path, extra="    seed: 7\n")
    assert cfg.modelle[0].seed == 7


def test_modell_seed_null_survives_dump_roundtrip(tmp_path):
    # Regression (F07/F25): dump_config_yaml must not drop `seed: null`, else the
    # config reloads with the default 42, silently re-enabling the fixed seed.
    cfg = _model_config(tmp_path, extra="    seed: null\n")
    assert cfg.modelle[0].seed is None
    dumped = dump_config_yaml(cfg)
    assert "seed:" in dumped  # the null seed is serialized, not dropped
    reloaded = config_from_yaml(dumped)
    assert reloaded.modelle[0].seed is None
    assert reloaded == cfg


def test_modell_seed_custom_survives_dump_roundtrip(tmp_path):
    cfg = _model_config(tmp_path, extra="    seed: 7\n")
    reloaded = config_from_yaml(dump_config_yaml(cfg))
    assert reloaded.modelle[0].seed == 7
    assert reloaded == cfg


def test_modell_seed_null_survives_file_save_roundtrip(tmp_path):
    cfg = _model_config(tmp_path, extra="    seed: null\n")
    p = tmp_path / "roundtrip.yaml"
    save_config(cfg, p)
    assert load_config(p).modelle[0].seed is None


# --------------------------------------------------------------------------- #
# M4 §1.1 — reserved variable names (leading underscore)
# --------------------------------------------------------------------------- #
def test_variable_name_relevanz_rejected():
    text = "variablen:\n  - name: _relevanz\n    typ: nominal\n    kategorien: [a, b]\n"
    with pytest.raises(KonfigurationsFehler) as ei:
        codebuch_from_yaml(text)
    assert t("error.config.variable_name_reserved", name="_relevanz") in str(ei.value)


def test_variable_name_underscore_prefix_rejected():
    text = "variablen:\n  - name: _intern\n    typ: nominal\n    kategorien: [a, b]\n"
    with pytest.raises(KonfigurationsFehler) as ei:
        codebuch_from_yaml(text)
    assert t("error.config.variable_name_reserved", name="_intern") in str(ei.value)


def test_variable_normal_name_still_accepted():
    text = "variablen:\n  - name: haltung\n    typ: nominal\n    kategorien: [a, b]\n"
    cb = codebuch_from_yaml(text)
    assert cb.variablen_namen() == ["haltung"]


# --------------------------------------------------------------------------- #
# F19 — an empty variable list is rejected (would make the pipeline a no-op)
# --------------------------------------------------------------------------- #
def test_codebuch_empty_variablen_rejected_en():
    with pytest.raises(KonfigurationsFehler) as ei:
        codebuch_from_yaml("variablen: []\n")
    assert t("error.config.no_variables") in str(ei.value)


def test_codebuch_empty_variablen_rejected_de():
    set_language("de")
    with pytest.raises(KonfigurationsFehler) as ei:
        codebuch_from_yaml("variablen: []\n")
    assert t("error.config.no_variables") in str(ei.value)
    assert "mindestens eine Variable" in str(ei.value)
    # (autouse fixture restores English afterwards)
