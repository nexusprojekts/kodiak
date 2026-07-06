"""Tests for kodiak.stability (prompt-stability module, plan §8.9).

All runs are offline: paraphrase generation and coding use the deterministic mock
path (``force_mock=True`` / ``provider="mock"``), so the whole diagnostic runs
without a network call. MockLLM ignores the system prompt (it hashes over
segment/variable/model-name only), so every prompt variant yields identical
codings and the inter-prompt alpha is 1.0 — the deterministic fixed point this
module is exercised against. See docs/dev/M5_CONTRACT.md §4.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kodiak import cli, stability, workflow
from kodiak.config import (
    Config,
    ImportConfig,
    KodiakError,
    KonfigurationsFehler,
    ModellConfig,
    ProjektConfig,
    RelevanzfilterConfig,
    SegmentierungConfig,
    StabilitaetConfig,
    init_project,
    load_codebuch,
    read_codebuch_raw,
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.prompts import SYSTEM_TEMPLATE, prompt_version_hash, render_template_text

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #
def _config(
    *,
    models=("mock-a", "mock-b"),
    filter_aktiv: bool = False,
    paraphrasen: int = 5,
    subsample_n: int = 30,
) -> Config:
    return Config(
        projekt=ProjektConfig(name="stab-test"),
        import_=ImportConfig(
            importer="generic_csv",
            params={
                "datei": str((EXAMPLES / "beispiel_daten.csv").resolve()),
                "spalten": {
                    "id": "id",
                    "text": "text",
                    "datum": "datum",
                    "meta": ["quelle"],
                },
            },
        ),
        modelle=[ModellConfig(name=n, provider="mock") for n in models],
        segmentierung=SegmentierungConfig(strategie="ganzer_text"),
        relevanzfilter=RelevanzfilterConfig(aktiv=filter_aktiv),
        stabilitaet=StabilitaetConfig(paraphrasen=paraphrasen, subsample_n=subsample_n),
    )


def _codebuch():
    return load_codebuch(EXAMPLES / "beispiel_codebuch.yaml")


def _codebuch_raw() -> str:
    return read_codebuch_raw(EXAMPLES / "beispiel_codebuch.yaml")


def _open_db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "projekt.db")
    db.init_schema()
    return db


def _imported_segmented(tmp_path: Path, config: Config):
    """Import + segment the example corpus (20 segments); return (db, cb, raw)."""
    db = _open_db(tmp_path)
    codebuch = _codebuch()
    raw = _codebuch_raw()
    workflow.run_import(db, config, project_dir=tmp_path)
    workflow.run_segment(db, config)
    return db, codebuch, raw


def _count_codings(db: Database) -> int:
    return sum(1 for _ in db.iter_codings())


# --------------------------------------------------------------------------- #
# Paraphrase validation
# --------------------------------------------------------------------------- #
def test_validate_paraphrase_accepts_scaffold():
    stability._validate_paraphrase(SYSTEM_TEMPLATE, 1)  # no raise


def test_validate_paraphrase_missing_slot():
    broken = SYSTEM_TEMPLATE.replace("{schema}", "AUSGABEFORMAT")
    with pytest.raises(KodiakError) as exc:
        stability._validate_paraphrase(broken, 3)
    assert str(exc.value) == t("error.stability.paraphrase_ungueltig", index=3)


def test_validate_paraphrase_extra_field():
    broken = SYSTEM_TEMPLATE + "\n{unerwartet}"
    with pytest.raises(KodiakError) as exc:
        stability._validate_paraphrase(broken, 2)
    assert str(exc.value) == t("error.stability.paraphrase_ungueltig", index=2)


def test_validate_paraphrase_duplicate_slot():
    broken = SYSTEM_TEMPLATE + "\n{kontext}"  # kontext now twice
    with pytest.raises(KodiakError) as exc:
        stability._validate_paraphrase(broken, 4)
    assert str(exc.value) == t("error.stability.paraphrase_ungueltig", index=4)


def test_validate_paraphrase_malformed_brace():
    with pytest.raises(KodiakError):
        stability._validate_paraphrase("{kontext} {codebuch} {schema} {", 1)


# --------------------------------------------------------------------------- #
# Save / load roundtrip + file-level errors
# --------------------------------------------------------------------------- #
def test_save_load_roundtrip(tmp_path):
    path = tmp_path / "stabilitaet_paraphrasen.yaml"
    texts = ["Paraphrase eins {kontext} {codebuch} {schema}", "zwei"]
    stability.save_paraphrases(path, texts, erzeugt_von="mock-a")
    assert path.exists()
    assert "erzeugt_von" in path.read_text(encoding="utf-8")
    assert stability.load_paraphrases(path) == texts


def test_load_paraphrases_broken_yaml(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text("paraphrasen: [unbalanced", encoding="utf-8")
    with pytest.raises(KodiakError) as exc:
        stability.load_paraphrases(path)
    assert str(path) in str(exc.value)


def test_load_paraphrases_missing_list(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text("erzeugt_von: mock\n", encoding="utf-8")
    with pytest.raises(KodiakError) as exc:
        stability.load_paraphrases(path)
    assert str(path) in str(exc.value)


def test_load_paraphrases_empty_list(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text("paraphrasen: []\n", encoding="utf-8")
    with pytest.raises(KodiakError):
        stability.load_paraphrases(path)


# --------------------------------------------------------------------------- #
# Mock paraphrase generation
# --------------------------------------------------------------------------- #
def test_generate_paraphrases_mock_deterministic():
    config = _config(paraphrasen=5)
    cb = _codebuch()
    texts_a, name_a = stability.generate_paraphrases(
        config, cb, env={}, force_mock=True
    )
    texts_b, name_b = stability.generate_paraphrases(
        config, cb, env={}, force_mock=True
    )
    assert texts_a == texts_b  # deterministic
    assert name_a == name_b == "mock-a"  # first active model
    assert len(texts_a) == 5
    assert len(set(texts_a)) == 5  # distinct
    for i, text in enumerate(texts_a, start=1):
        stability._validate_paraphrase(text, i)  # every mock text is valid


def test_generate_paraphrases_no_active_model():
    config = _config()
    config.modelle[0].aktiv = False
    config.modelle[1].aktiv = False
    with pytest.raises(KonfigurationsFehler):
        stability.generate_paraphrases(config, _codebuch(), env={}, force_mock=True)


# --------------------------------------------------------------------------- #
# run_stability — mock end to end
# --------------------------------------------------------------------------- #
def test_run_stability_mock_e2e(tmp_path):
    config = _config()
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        result = stability.run_stability(
            db, config, codebuch, codebuch_raw=raw, env={},
            project_dir=tmp_path, ergebnisse=erg, n=6, force_mock=True,
        )
        assert result.generated is True
        assert result.n_segments == 6
        assert len(result.varianten) == 6  # original + 5 paraphrases
        assert result.paraphrase_path.exists()

        # 1 + 5 prompt versions, all with distinct hashes.
        pvs = db.list_prompt_versions()
        assert len(pvs) == 6
        assert len({pv["hash"] for pv in pvs}) == 6

        # 6 segments x 6 variants x 2 models x 2 variables = 144 codings.
        assert _count_codings(db) == 144

        # Alpha 1.0 for every model x variable (MockLLM ignores the system prompt).
        for model, per_var in result.alphas.items():
            assert set(per_var) == {"haltung", "fokus"}
            for info in per_var.values():
                assert info["alpha"] == 1.0
                assert info["n_units"] == 6
                assert info["n_varianten"] == 6
        assert set(result.alphas) == {"mock-a", "mock-b"}

        # stabilitaet.json schema (exact key set).
        data = json.loads(result.json_path.read_text("utf-8"))
        assert set(data) == {
            "erzeugt_am", "seed", "n_segmente", "segment_ids", "n_paraphrasen",
            "varianten", "paraphrasen_datei", "modelle", "warnungen",
        }
        assert data["seed"] == stability.STABILITY_SEED
        assert data["n_segmente"] == 6
        assert data["n_paraphrasen"] == 5
        assert len(data["segment_ids"]) == 6
        assert data["paraphrasen_datei"] == stability.PARAPHRASE_FILENAME
        for v in data["varianten"]:
            assert set(v) == {"label", "hash", "prompt_version_id"}
        assert data["varianten"][0]["label"] == "Original"

        # Resume: a second call re-uses the paraphrase file and codes nothing new.
        before = _count_codings(db)
        result2 = stability.run_stability(
            db, config, codebuch, codebuch_raw=raw, env={},
            project_dir=tmp_path, ergebnisse=erg, n=6, force_mock=True,
        )
        assert result2.generated is False
        assert _count_codings(db) == before
    finally:
        db.close()


def test_run_stability_nur_erzeugen(tmp_path):
    config = _config()
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        result = stability.run_stability(
            db, config, codebuch, codebuch_raw=raw, env={},
            project_dir=tmp_path, ergebnisse=erg, force_mock=True,
            nur_erzeugen=True,
        )
        assert result.json_path is None
        assert result.varianten == []
        assert result.alphas == {}
        assert result.paraphrase_path.exists()
        assert not (erg / "stabilitaet.json").exists()
        assert _count_codings(db) == 0  # nothing coded
    finally:
        db.close()


def test_run_stability_empty_db(tmp_path):
    config = _config()
    db = _open_db(tmp_path)  # no import/segment -> no segments
    try:
        with pytest.raises(KodiakError) as exc:
            stability.run_stability(
                db, config, _codebuch(), codebuch_raw=_codebuch_raw(), env={},
                project_dir=tmp_path, ergebnisse=tmp_path / "ergebnisse",
                force_mock=True,
            )
        assert str(exc.value) == t("error.stability.keine_segmente")
    finally:
        db.close()


def test_run_stability_samples_only_relevant(tmp_path):
    config = _config(filter_aktiv=True)
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    erg = tmp_path / "ergebnisse"
    try:
        seg_ids = [int(s["id"]) for s in db.iter_segments()]
        relevant = set(seg_ids[:8])
        # Decide EVERY segment (none may stay NULL, else run_coding refuses).
        for sid in seg_ids:
            db.set_relevance(
                segment_id=sid, relevant=(sid in relevant), source="schlagwort"
            )
        result = stability.run_stability(
            db, config, codebuch, codebuch_raw=raw, env={},
            project_dir=tmp_path, ergebnisse=erg, n=6, force_mock=True,
        )
        data = json.loads(result.json_path.read_text("utf-8"))
        assert set(data["segment_ids"]) <= relevant
        assert result.n_segments == 6
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Fallback hardening (db level)
# --------------------------------------------------------------------------- #
def test_scoped_latest_prompt_version_ignores_paraphrases(tmp_path):
    config = _config()
    db, codebuch, raw = _imported_segmented(tmp_path, config)
    try:
        result = stability.run_stability(
            db, config, codebuch, codebuch_raw=raw, env={},
            project_dir=tmp_path, ergebnisse=tmp_path / "ergebnisse", n=6,
            force_mock=True,
        )
        original_pv = result.varianten[0]["prompt_version_id"]
        last_paraphrase_pv = result.varianten[-1]["prompt_version_id"]
        # Unscoped: the newest version is a paraphrase.
        assert db.latest_prompt_version_id() == last_paraphrase_pv
        # Scoped to the fixed skeleton: the "Original" variant's version.
        assert db.latest_prompt_version_id(
            template_text=render_template_text()
        ) == original_pv
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# CLI stability subcommand
# --------------------------------------------------------------------------- #
def _cli_project(tmp_path: Path, name: str = "stab") -> Path:
    """Init a project, import + segment offline; return the project root."""
    paths = init_project(str(tmp_path / "projekte" / name))
    shutil.copy(EXAMPLES / "beispiel_daten.csv", paths.eingang / "beispiel_daten.csv")
    shutil.copy(EXAMPLES / "beispiel_codebuch.yaml", paths.codebuch_yaml)
    config = Config(
        sprache="en",
        projekt=ProjektConfig(name=name),
        import_=ImportConfig(
            importer="generic_csv",
            params={
                "datei": "daten/eingang/beispiel_daten.csv",
                "spalten": {"id": "id", "text": "text", "datum": "datum"},
            },
        ),
        modelle=[
            ModellConfig(name="mock-a", provider="mock"),
            ModellConfig(name="mock-b", provider="mock"),
        ],
    )
    save_config(config, paths.config_yaml)
    db = Database(paths.db)
    db.init_schema()
    try:
        workflow.run_import(db, config, project_dir=paths.root)
        workflow.run_segment(db, config)
    finally:
        db.close()
    return paths.root


def test_cli_stability_mock(tmp_path, capsys):
    root = _cli_project(tmp_path)
    ret = cli.main(["stability", "--mock", "--n", "4", "--projekt", str(root)])
    assert ret == 0
    out = capsys.readouterr().out
    assert t("cli.stability.result_header") in out
    assert (root / "ergebnisse" / "stabilitaet.json").exists()
    assert (root / "stabilitaet_paraphrasen.yaml").exists()


def test_cli_stability_nur_erzeugen(tmp_path, capsys):
    root = _cli_project(tmp_path, name="stab-gen")
    ret = cli.main(
        ["stability", "--mock", "--nur-erzeugen", "--projekt", str(root)]
    )
    assert ret == 0
    out = capsys.readouterr().out
    assert t("cli.stability.paraphrases_generated", n=5, pfad=root / "stabilitaet_paraphrasen.yaml") in out
    assert (root / "stabilitaet_paraphrasen.yaml").exists()
    assert not (root / "ergebnisse" / "stabilitaet.json").exists()
    # Nothing was coded.
    db = Database(root / "projekt.db")
    try:
        assert sum(1 for _ in db.iter_codings()) == 0
    finally:
        db.close()
