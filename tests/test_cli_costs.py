"""CLI pre-run cost estimate + cost-limit abort (plan §8.4, M5 WP-C).

These drive ``kodiak.cli.main(["code", ...])`` over a scratch project built from
the shipped ``examples/`` corpus. All runs are offline: mock models code without
a network call, and the cost-limit abort fires *before* ``workflow.run_code`` is
reached, so no provider is ever constructed for a priced ``openai_compatible``
model.

Assertions on user-facing text go through ``t(...)`` so they stay correct
whether the ``cli.code.cost_*`` keys are already in the i18n catalog (WP-I) or
still resolve to the visible sentinel — the CLI and the test both render via the
same ``t()`` call. The behavioral checks (exit code, DB state, ``estimate_cost``
arithmetic) verify the logic independently of the catalog.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from kodiak import cli, workflow
from kodiak.coding import estimate_cost
from kodiak.config import (
    CodierungConfig,
    Config,
    ImportConfig,
    ModellConfig,
    ProjektConfig,
    init_project,
    load_codebuch,
    load_config,
    save_config,
)
from kodiak.db import Database
from kodiak.i18n import t

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLES = _REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Project fixture
# --------------------------------------------------------------------------- #
def _prepare_project(
    tmp_path: Path,
    *,
    modelle: list[ModellConfig],
    kostenlimit_eur: float | None = None,
):
    """Create a prepared, seeded project (import + segment run offline)."""
    root = tmp_path / "projekte" / "costs"
    paths = init_project(str(root))

    shutil.copy(
        _EXAMPLES / "beispiel_daten.csv", paths.eingang / "beispiel_daten.csv"
    )
    shutil.copy(_EXAMPLES / "beispiel_codebuch.yaml", paths.codebuch_yaml)

    config = Config(
        sprache="en",
        projekt=ProjektConfig(name="costs"),
        import_=ImportConfig(
            importer="generic_csv",
            params={
                "datei": "daten/eingang/beispiel_daten.csv",
                "spalten": {"id": "id", "text": "text", "datum": "datum"},
            },
        ),
        modelle=modelle,
        codierung=CodierungConfig(kostenlimit_eur=kostenlimit_eur),
    )
    save_config(config, paths.config_yaml)

    db = Database(paths.db)
    db.init_schema()
    try:
        workflow.run_import(db, config, project_dir=paths.root)
        workflow.run_segment(db, config)
    finally:
        db.close()
    return paths


def _load(paths):
    config = load_config(paths.config_yaml)
    codebuch = load_codebuch(paths.codebuch_yaml)
    return config, codebuch


def _expected_total(config, codebuch, n_segments: int) -> float:
    """Reproduce the CLI's total-of-known-estimates for exact string matching."""
    costs = estimate_cost(config, codebuch, n_segments)
    total = 0.0
    for m in config.aktive_modelle():
        no_prices = (
            m.preis_prompt_eur_pro_1k is None
            and m.preis_completion_eur_pro_1k is None
        )
        if no_prices and m.provider != "mock":
            continue
        total += costs.get(m.name, 0.0)
    return total


def _count_codings(paths) -> int:
    db = Database(paths.db)
    try:
        return sum(1 for _ in db.iter_codings())
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# (a) mock models -> 0.00 rows, total 0.00
# --------------------------------------------------------------------------- #
def test_cost_estimate_mock_models_zero(tmp_path, capsys):
    paths = _prepare_project(
        tmp_path,
        modelle=[
            ModellConfig(name="mock-a", provider="mock"),
            ModellConfig(name="mock-b", provider="mock"),
        ],
    )
    proj = ["--projekt", str(paths.root)]
    ret = cli.main(["code", "--mock", *proj])
    assert ret == 0

    out = capsys.readouterr().out
    # Header uses the relevant/all segment count (filter inactive -> all = 20).
    assert t("cli.code.cost_header", n_segments=20) in out
    # Each mock model shows a 0.00 estimate; the total is 0.00.
    assert t("cli.code.cost_row", model="mock-a", eur="0.00") in out
    assert t("cli.code.cost_row", model="mock-b", eur="0.00") in out
    assert t("cli.code.cost_total", eur="0.00") in out


# --------------------------------------------------------------------------- #
# (b) priced openai_compatible model -> correct arithmetic
# --------------------------------------------------------------------------- #
def test_cost_estimate_priced_model_arithmetic(tmp_path, capsys):
    modelle = [
        ModellConfig(
            name="gpt",
            provider="openai_compatible",
            modell_id="gpt-x",
            base_url="http://localhost:9/v1",
            key_env="UNUSED_KEY",
            preis_prompt_eur_pro_1k=0.01,
            preis_completion_eur_pro_1k=0.03,
        ),
    ]
    paths = _prepare_project(tmp_path, modelle=modelle)
    config, codebuch = _load(paths)

    # Hand-computed estimate via the shared cost core (no cost limit -> proceeds).
    expected = estimate_cost(config, codebuch, 20)["gpt"]
    assert expected > 0.0

    proj = ["--projekt", str(paths.root)]
    # --mock coerces the priced model to a mock coder for the actual run, so the
    # estimate reflects the configured prices while the run stays offline.
    ret = cli.main(["code", "--mock", *proj])
    assert ret == 0

    out = capsys.readouterr().out
    assert t("cli.code.cost_row", model="gpt", eur=f"{expected:.2f}") in out
    assert t("cli.code.cost_total", eur=f"{expected:.2f}") in out


# --------------------------------------------------------------------------- #
# (c) priceless non-mock model -> cost_row_unknown
# --------------------------------------------------------------------------- #
def test_cost_estimate_priceless_model_unknown(tmp_path, capsys):
    modelle = [
        ModellConfig(
            name="local-llama",
            provider="ollama",
            modell_id="llama3",
            base_url="http://localhost:11434",
        ),
    ]
    paths = _prepare_project(tmp_path, modelle=modelle)
    proj = ["--projekt", str(paths.root)]
    ret = cli.main(["code", "--mock", *proj])
    assert ret == 0

    out = capsys.readouterr().out
    assert t("cli.code.cost_row_unknown", model="local-llama") in out
    # Unknown-price models never appear as a priced row.
    assert t("cli.code.cost_row", model="local-llama", eur="0.00") not in out
    # No known estimate -> total is 0.00.
    assert t("cli.code.cost_total", eur="0.00") in out


# --------------------------------------------------------------------------- #
# (d) cost limit exceeded -> abort before the run, nothing coded
# --------------------------------------------------------------------------- #
def test_cost_limit_aborts_before_run(tmp_path, capsys):
    modelle = [
        ModellConfig(
            name="gpt",
            provider="openai_compatible",
            modell_id="gpt-x",
            base_url="http://localhost:9/v1",
            key_env="UNUSED_KEY",
            preis_prompt_eur_pro_1k=0.05,
            preis_completion_eur_pro_1k=0.10,
        ),
    ]
    paths = _prepare_project(tmp_path, modelle=modelle, kostenlimit_eur=0.01)
    config, codebuch = _load(paths)
    expected_total = _expected_total(config, codebuch, 20)
    assert expected_total > 0.01  # precondition: the estimate must exceed the cap

    proj = ["--projekt", str(paths.root)]
    # No --mock and no --trotzdem -> the run must be refused before it starts.
    ret = cli.main(["code", *proj])
    assert ret == 1

    captured = capsys.readouterr()
    assert (
        t("cli.code.cost_limit_abort", eur=f"{expected_total:.2f}", limit=0.01)
        in captured.err
    )
    # The hard guarantee: no coding was written (run never started).
    assert _count_codings(paths) == 0


# --------------------------------------------------------------------------- #
# (e) --trotzdem overrides the limit; --mock keeps the run offline
# --------------------------------------------------------------------------- #
def test_cost_limit_overridden_by_trotzdem(tmp_path):
    modelle = [
        ModellConfig(
            name="gpt",
            provider="openai_compatible",
            modell_id="gpt-x",
            base_url="http://localhost:9/v1",
            key_env="UNUSED_KEY",
            preis_prompt_eur_pro_1k=0.05,
            preis_completion_eur_pro_1k=0.10,
        ),
    ]
    paths = _prepare_project(tmp_path, modelle=modelle, kostenlimit_eur=0.01)
    proj = ["--projekt", str(paths.root)]
    # --trotzdem bypasses the abort; --mock forces the run to code offline.
    ret = cli.main(["code", "--trotzdem", "--mock", *proj])
    assert ret == 0

    # The run proceeded: codings exist (20 segments x 2 variables x 1 model).
    assert _count_codings(paths) > 0


# --------------------------------------------------------------------------- #
# (f) stability cost preview counts variants from the on-disk paraphrase file
# --------------------------------------------------------------------------- #
def _priced_model() -> ModellConfig:
    # High enough per-1k prices that a x6 vs x7 scaling is visible at 2 decimals.
    return ModellConfig(
        name="gpt",
        provider="openai_compatible",
        modell_id="gpt-x",
        base_url="http://localhost:9/v1",
        key_env="UNUSED_KEY",
        preis_prompt_eur_pro_1k=0.5,
        preis_completion_eur_pro_1k=1.0,
    )


def test_stability_cost_preview_scales_by_onfile_paraphrase_count(tmp_path, capsys):
    """F15 regression: the stability cost preview derives the variant count from
    the (user-editable) on-disk paraphrase file (1 + file count), not from
    ``config.stabilitaet.paraphrasen`` — so an edited file that diverges from the
    config value is priced correctly."""
    from kodiak import stability

    paths = _prepare_project(tmp_path, modelle=[_priced_model()])
    config, codebuch = _load(paths)
    assert config.stabilitaet.paraphrasen == 5  # config value stays at the default

    # Hand-edit the paraphrase file to SIX valid scaffolds while config says five
    # -> the run codes 1 + 6 = 7 variants, not 1 + 5 = 6.
    para_path = paths.root / stability.PARAPHRASE_FILENAME
    stability.save_paraphrases(
        para_path, stability._mock_paraphrases(6), erzeugt_von="mock"
    )

    n_sample = 4
    per_model = estimate_cost(config, codebuch, n_sample)["gpt"]
    assert round(per_model * 7, 2) != round(per_model * 6, 2)  # distinguishable

    ret = cli.main(
        ["stability", "--mock", "--n", str(n_sample), "--projekt", str(paths.root)]
    )
    assert ret == 0

    out = capsys.readouterr().out
    # Priced by 7 variants (file 6 + original), never the config-only 6.
    assert t("cli.code.cost_row", model="gpt", eur=f"{per_model * 7:.2f}") in out
    assert t("cli.code.cost_total", eur=f"{per_model * 7:.2f}") in out
    assert t("cli.code.cost_row", model="gpt", eur=f"{per_model * 6:.2f}") not in out


def test_stability_cost_preview_falls_back_to_config_when_no_file(tmp_path, capsys):
    """F15: with no paraphrase file yet on disk the preview cannot know the count,
    so it falls back to ``1 + config.stabilitaet.paraphrasen`` (best estimate)."""
    from kodiak import stability

    paths = _prepare_project(tmp_path, modelle=[_priced_model()])
    config, codebuch = _load(paths)
    para_path = paths.root / stability.PARAPHRASE_FILENAME
    assert not para_path.exists()  # nothing generated yet

    n_sample = 4
    per_model = estimate_cost(config, codebuch, n_sample)["gpt"]
    expected_variants = 1 + config.stabilitaet.paraphrasen  # 6

    ret = cli.main(
        ["stability", "--mock", "--n", str(n_sample), "--projekt", str(paths.root)]
    )
    assert ret == 0

    out = capsys.readouterr().out
    assert (
        t("cli.code.cost_total", eur=f"{per_model * expected_variants:.2f}") in out
    )
