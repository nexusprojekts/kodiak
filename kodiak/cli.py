"""CLI: init | import | segment | filter | code | pilot | review | analyze | stability.

The command-line interface wires the pipeline together as thin adapters over
:mod:`kodiak.workflow` (the shared orchestration layer that the Streamlit UI
also drives). Each ``cmd_*`` translates an argparse ``Namespace`` into a workflow
call and renders the localized output; the sampling/import logic that ``review``
and ``pilot`` share lives in :mod:`kodiak.workflow`.

Every subcommand except ``init`` takes ``--projekt <name-or-path>`` plus optional
``--config`` / ``--codebuch`` / ``--db`` / ``--ergebnisse`` overrides. ``.env`` is
loaded once at the start of :func:`main` (current working directory upward, then
``<project_dir>/.env``). Any :class:`~kodiak.config.KodiakError` is turned into a
localized message on stderr with exit code 1.

Language resolution (M2_CONTRACT §0): :func:`main` first sets the language from
``KODIAK_SPRACHE`` (default ``en``) so argparse help renders in the startup
language; each ``cmd_*`` then calls ``set_language(config.sprache)`` right after
``load_config`` succeeds. ``init`` has no config and stays in the startup
language. All identifiers/docstrings are English; user-facing output goes through
the :mod:`kodiak.i18n` catalog.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from dotenv import load_dotenv

from kodiak import stability, workflow
from kodiak.coding import CodingProgress, estimate_cost
from kodiak.config import (
    KodiakError,
    ProjectPaths,
    init_project,
    load_codebuch,
    load_config,
    project_paths,
    read_codebuch_raw,
    resolve_project_dir,
)
from kodiak.db import Database
from kodiak.i18n import set_language, t
from kodiak.reliability import ReliabilityReport


# Location of the shipped starter files copied by ``init``. These live *inside*
# the package (``kodiak/examples/``) so an installed wheel can scaffold a usable
# project — the repo-root ``examples/`` dir is not shipped in the wheel.
_EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"


# --------------------------------------------------------------------------- #
# Path / database helpers
# --------------------------------------------------------------------------- #
def _resolve_paths(args: argparse.Namespace) -> ProjectPaths:
    """Resolve the project layout, applying any per-file CLI overrides."""
    root = resolve_project_dir(args.projekt)
    paths = project_paths(root)
    if getattr(args, "config", None):
        paths = replace(paths, config_yaml=Path(args.config))
    if getattr(args, "codebuch", None):
        paths = replace(paths, codebuch_yaml=Path(args.codebuch))
    if getattr(args, "db", None):
        paths = replace(paths, db=Path(args.db))
    if getattr(args, "ergebnisse", None):
        paths = replace(paths, ergebnisse=Path(args.ergebnisse))
    return paths


def _open_db(paths: ProjectPaths) -> Database:
    """Open (creating parent dirs) the project database and ensure the schema."""
    paths.db.parent.mkdir(parents=True, exist_ok=True)
    db = Database(paths.db)
    db.init_schema()
    return db


# --------------------------------------------------------------------------- #
# init
# --------------------------------------------------------------------------- #
def cmd_init(args: argparse.Namespace) -> int:
    """Create a new project directory tree with starter config + codebook.

    Stays in the startup language: ``init`` runs before any config exists.
    """
    paths = init_project(args.name)

    copied: list[str] = []
    missing: list[str] = []
    for src_name, dst in (
        ("beispiel_config.yaml", paths.config_yaml),
        ("beispiel_codebuch.yaml", paths.codebuch_yaml),
    ):
        if dst.exists():
            continue
        src = _EXAMPLES_DIR / src_name
        if src.exists():
            shutil.copy(src, dst)
            copied.append(dst.name)
        else:
            missing.append(src_name)

    print(t("cli.init.created", root=paths.root))
    if copied:
        print(t("cli.init.templates_copied", names=", ".join(copied)))
    # Defensive: if a starter source is absent (e.g. a broken install), say so
    # loudly instead of silently producing a config-less, unusable project.
    if missing:
        print(t("cli.init.starter_missing", names=", ".join(missing)))
    print(t("cli.init.next_steps", eingang=paths.eingang))
    return 0


# --------------------------------------------------------------------------- #
# import
# --------------------------------------------------------------------------- #
def cmd_import(args: argparse.Namespace) -> int:
    """Import documents from the configured importer into the project database."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)

    db = _open_db(paths)
    try:
        result = workflow.run_import(db, config, project_dir=paths.root)
    finally:
        db.close()

    print(t("cli.import.result", n_new=result.n_new, n_skip=result.n_skipped))
    return 0


# --------------------------------------------------------------------------- #
# segment
# --------------------------------------------------------------------------- #
def cmd_segment(args: argparse.Namespace) -> int:
    """Segment every not-yet-segmented document per the configured strategy."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)

    db = _open_db(paths)
    try:
        result = workflow.run_segment(db, config)
    finally:
        db.close()

    # Regroup the (source_id, position) pairs into one warning line per document
    # (matches the M1 console output; insertion order is preserved).
    grouped: dict[str, list[int]] = defaultdict(list)
    for source_id, pos in result.long_segments:
        grouped[source_id].append(pos)
    for source_id, positions in grouped.items():
        print(
            t(
                "cli.segment.warn_long",
                source_id=source_id,
                positions=", ".join(str(p) for p in positions),
            ),
            file=sys.stderr,
        )

    print(
        t(
            "cli.segment.result",
            n_segments=result.n_segments,
            n_docs=result.n_documents,
        )
    )
    return 0


# --------------------------------------------------------------------------- #
# filter
# --------------------------------------------------------------------------- #
def _make_filter_progress_callback():
    """Return a stdout progress callback for the relevance filter (single line)."""

    def _progress(p) -> None:  # p: relevance.FilterProgress
        sys.stdout.write(
            "\r" + t("cli.filter.progress", done=p.done, total=p.total)
        )
        sys.stdout.flush()

    return _progress


def cmd_filter(args: argparse.Namespace) -> int:
    """Run the two-stage relevance filter over all segments (``--mock`` forces mock)."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)
    codebuch = load_codebuch(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        result = workflow.run_filter(
            db,
            config,
            codebuch,
            env=os.environ,
            progress=_make_filter_progress_callback(),
            force_mock=args.mock,
            alle=args.alle,
            log_dir=paths.log,
        )
    finally:
        db.close()

    print()  # terminate the progress line
    print(
        t(
            "cli.filter.done",
            n_relevant=result.n_relevant,
            n_irrelevant=result.n_irrelevant,
            n_fehler=result.n_fehler,
            n_uebersprungen=result.n_uebersprungen,
        )
    )
    return 0


# --------------------------------------------------------------------------- #
# code
# --------------------------------------------------------------------------- #
def _make_progress_callback():
    """Return a stdout progress callback rendering a single updating line."""

    def _progress(p: CodingProgress) -> None:
        sys.stdout.write(
            "\r"
            + t(
                "cli.code.progress",
                modell=p.modell,
                done=p.done,
                total=p.total,
                ok=p.ok,
                invalid=p.invalid,
            )
        )
        sys.stdout.flush()

    return _progress


def _print_cost_estimate(
    config,
    codebuch,
    n_segments: int,
    *,
    force_mock: bool,
    trotzdem: bool,
) -> int | None:
    """Print the pre-run cost estimate (plan §8.4) and enforce the cost limit.

    Returns ``1`` to abort *before* the run when ``codierung.kostenlimit_eur`` is
    set, the summed estimate exceeds it, and neither ``--trotzdem`` nor
    ``--mock`` was passed (mock runs cost nothing and are never aborted).
    Otherwise returns ``None`` and the caller proceeds. The estimate is computed
    from the configured prices only — no provider is constructed here.
    """
    costs = estimate_cost(config, codebuch, n_segments)
    print(t("cli.code.cost_header", n_segments=n_segments))
    total = 0.0
    for modell in config.aktive_modelle():
        no_prices = (
            modell.preis_prompt_eur_pro_1k is None
            and modell.preis_completion_eur_pro_1k is None
        )
        if no_prices and modell.provider != "mock":
            print(t("cli.code.cost_row_unknown", model=modell.name))
        else:
            eur = costs.get(modell.name, 0.0)
            total += eur
            print(t("cli.code.cost_row", model=modell.name, eur=f"{eur:.2f}"))
    print(t("cli.code.cost_total", eur=f"{total:.2f}"))

    limit = config.codierung.kostenlimit_eur
    if limit is not None and total > limit and not trotzdem and not force_mock:
        print(
            t("cli.code.cost_limit_abort", eur=f"{total:.2f}", limit=limit),
            file=sys.stderr,
        )
        return 1
    return None


def cmd_code(args: argparse.Namespace) -> int:
    """Code all segments with every active model (``--mock`` forces the mock)."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)
    codebuch = load_codebuch(paths.codebuch_yaml)
    codebuch_raw = read_codebuch_raw(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        # Pre-run cost estimate + hard cost-limit abort (plan §8.4). The worklist
        # size mirrors the coding guard: relevant-only when the filter is active.
        if config.relevanzfilter.aktiv:
            n_segments = db.count_segments_by_relevance()["relevant"]
        else:
            n_segments = db.count_segments()
        abort = _print_cost_estimate(
            config, codebuch, n_segments, force_mock=args.mock, trotzdem=args.trotzdem
        )
        if abort is not None:
            return abort

        result = workflow.run_code(
            db,
            config,
            codebuch,
            codebuch_raw=codebuch_raw,
            env=os.environ,
            progress=_make_progress_callback(),
            force_mock=args.mock,
            log_dir=paths.log,
        )
    finally:
        db.close()

    print()  # terminate the progress line
    for name, s in result.stats.items():
        print(
            t(
                "cli.code.model_done",
                name=name,
                n_ok=s["n_ok"],
                n_invalid=s["n_invalid"],
                n_calls=s["n_calls"],
                tokens=s["tokens"],
                kosten=f"{s['kosten_eur']:.4f}",
            )
        )
        if s.get("n_provider_fehler", 0) > 0 or s.get("fehler"):
            fehler = s.get("fehler") or t("cli.code.connection_failed")
            # The catalog merges the M1 two-line pause message (incl. the resume
            # hint) into one string; printed to stderr for M1 parity.
            print(
                t(
                    "cli.code.paused",
                    name=name,
                    n=s.get("n_provider_fehler", 0),
                    fehler=fehler,
                ),
                file=sys.stderr,
            )
    return 1 if result.paused else 0


# --------------------------------------------------------------------------- #
# pilot
# --------------------------------------------------------------------------- #
def cmd_pilot(args: argparse.Namespace) -> int:
    """Run a pilot round on a small random sample (``--mock`` forces the mock)."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)
    codebuch = load_codebuch(paths.codebuch_yaml)
    codebuch_raw = read_codebuch_raw(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        result = workflow.run_pilot(
            db,
            config,
            codebuch,
            codebuch_raw=codebuch_raw,
            env=os.environ,
            ergebnisse=paths.ergebnisse,
            n=args.n,
            reihenfolge_test=args.reihenfolge_test,
            force_mock=args.mock,
            progress=_make_progress_callback(),
        )
    finally:
        db.close()

    print()  # terminate the progress line
    print(
        t(
            "cli.pilot.sample",
            n=len(result.sample_ids),
            path=paths.ergebnisse / "pilotstichprobe.csv",
        )
    )
    # Per-model stats (same rendering as ``code``), including any paused model.
    for name, s in result.stats.items():
        print(
            t(
                "cli.code.model_done",
                name=name,
                n_ok=s["n_ok"],
                n_invalid=s["n_invalid"],
                n_calls=s["n_calls"],
                tokens=s["tokens"],
                kosten=f"{s['kosten_eur']:.4f}",
            )
        )
        if s.get("n_provider_fehler", 0) > 0 or s.get("fehler"):
            fehler = s.get("fehler") or t("cli.code.connection_failed")
            print(
                t(
                    "cli.code.paused",
                    name=name,
                    n=s.get("n_provider_fehler", 0),
                    fehler=fehler,
                ),
                file=sys.stderr,
            )

    # Diagnostic consistency table (same layout as analyze) + dissent count.
    _print_report(t("cli.pilot.konsistenz_titel"), result.report)
    print(f"\n{t('cli.pilot.dissens', n=len(result.dissens))}")

    # Category-order test block (or the localized skipped info).
    if result.order_test is not None:
        print(f"\n{t('cli.pilot.order_titel')}")
        for row in result.order_test:
            shift = f"{row.max_verschiebung * 100:.1f}"
            print(
                t(
                    "cli.pilot.order_zeile",
                    variable=row.variable,
                    coder=row.coder_name,
                    shift=shift,
                )
            )
    elif result.order_test_uebersprungen:
        print(f"\n{result.order_test_uebersprungen}")

    print(f"\n{t('cli.pilot.hinweis')}")
    return 1 if result.paused else 0


# --------------------------------------------------------------------------- #
# review
# --------------------------------------------------------------------------- #
def cmd_review(args: argparse.Namespace) -> int:
    """Draw or import the manual check list (blind coding sample)."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)
    codebuch = load_codebuch(paths.codebuch_yaml)
    codebuch_raw = read_codebuch_raw(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        if args.import_datei:
            n_written, n_skipped = workflow.import_review_csv(
                db,
                config,
                codebuch,
                path=Path(args.import_datei),
                codierer=args.codierer,
                ersetzen=getattr(args, "ersetzen", False),
                codebuch_raw=codebuch_raw,
            )
            if n_skipped:
                print(
                    t(
                        "cli.review.imported_with_skipped",
                        n_written=n_written,
                        n_skipped=n_skipped,
                    )
                )
            else:
                print(t("cli.review.imported", n_written=n_written))
        else:
            result = workflow.draw_review_sample(
                db, config, codebuch, ergebnisse=paths.ergebnisse,
                codebuch_raw=codebuch_raw,
            )
            print(t("cli.review.pruefliste_written", out_path=result.path))
            # Localized sampling warnings go to stderr after the success line.
            for warning in result.warnings:
                print(warning, file=sys.stderr)
    finally:
        db.close()
    return 0


# --------------------------------------------------------------------------- #
# analyze
# --------------------------------------------------------------------------- #
def _print_report(title: str, report: ReliabilityReport) -> None:
    """Print a compact localized summary of one reliability report."""
    print(f"\n{t('cli.analyze.report_title', title=title, coder_group=report.coder_group)}")
    for name, r in report.per_variable.items():
        if r.alpha is None:
            alpha_txt = t("cli.analyze.alpha_undefined")
        else:
            ci = ""
            if r.ci_low is not None and r.ci_high is not None:
                ci = t(
                    "cli.analyze.ci_suffix",
                    ci_low=f"{r.ci_low:.3f}",
                    ci_high=f"{r.ci_high:.3f}",
                )
            alpha_txt = f"{r.alpha:.3f}{ci}"
        print(
            t(
                "cli.analyze.report_line",
                name=name,
                messniveau=r.messniveau,
                alpha_txt=alpha_txt,
                n_units=r.n_units,
                n_coders=r.n_coders,
            )
        )


def cmd_analyze(args: argparse.Namespace) -> int:
    """Compute reliability (reportable/diagnostic), export datasets, write JSON."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)
    codebuch = load_codebuch(paths.codebuch_yaml)
    codebuch_raw = read_codebuch_raw(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        result = workflow.run_analyze(
            db,
            config,
            codebuch,
            codebuch_raw=codebuch_raw,
            ergebnisse=paths.ergebnisse,
            project_dir=paths.root,
        )
    finally:
        db.close()

    # Warnings to stderr (M1 parity), reports and export paths to stdout.
    for warning in result.warnings:
        print(warning, file=sys.stderr)
    for title, report in result.reports:
        _print_report(title, report)

    # M4: false-negative estimate of the relevance filter. With an estimate the
    # figures go to stdout; otherwise, while the filter is active, the missing-
    # estimate blind-spot hint is a warning on stderr (report.fn_hinweis).
    if result.fn_schaetzung is not None:
        fn = result.fn_schaetzung
        print(
            "\n"
            + t(
                "cli.analyze.fn_quote",
                quote=f"{fn['fn_quote'] * 100:.1f} %",
                n_relevant=fn["n_relevant_laut_mensch"],
                n_bewertet=fn["n_bewertet"],
                ci_low=f"{fn['ci_low']:.3f}",
                ci_high=f"{fn['ci_high']:.3f}",
            )
        )
    elif config.relevanzfilter.aktiv:
        print(t("report.fn_hinweis"), file=sys.stderr)

    # Confusion vs. human codings (only present with a coded random sample).
    if result.confusion:
        print(f"\n{t('cli.analyze.confusion_titel')}")
        for r in result.confusion:
            accuracy = (
                f"{r.accuracy:.3f}"
                if r.accuracy is not None
                else t("cli.analyze.alpha_undefined")
            )
            print(
                t(
                    "cli.analyze.confusion_zeile",
                    coder=r.pred_coder_name,
                    variable=r.variable,
                    accuracy=accuracy,
                    n=r.n_pairs,
                )
            )

    print(f"\n{t('cli.analyze.exports_written')}")
    for p in result.export_paths:
        print(f"  {p}")
    if result.zeitreihe_pfad is not None:
        print(f"  {result.zeitreihe_pfad}")
        # The Parquet twin (aggregate.export_timeseries always writes it) — listed
        # for parity with the datensatz/datensatz_wide twins already printed above.
        print(f"  {result.zeitreihe_pfad.with_suffix('.parquet')}")
    if result.methodenbericht_pfad is not None:
        print(f"  {result.methodenbericht_pfad}")
    if result.report_html is not None:
        print(
            t(
                "cli.analyze.reports",
                reliab=result.report_html,
                n=len(result.document_reports),
                dir=paths.ergebnisse / "reports",
            )
        )
    return 0


# --------------------------------------------------------------------------- #
# stability (plan §8.9 — diagnostic inter-prompt reliability)
# --------------------------------------------------------------------------- #
def _print_stability_cost(
    config, codebuch, n_sample: int, n_variants: int
) -> None:
    """Print a scaled pre-run cost estimate for the stability run (no abort).

    Each of the ``n_variants`` prompt variants codes the ``n_sample`` subsample
    once, so a per-model coding estimate is multiplied by the number of variants.
    Priceless non-mock models show the unknown-price row. No cost-limit abort
    here — the ``kostenlimit_eur`` runtime stop inside ``run_coding`` remains the
    hard guarantee.
    """
    costs = estimate_cost(config, codebuch, n_sample)
    print(t("cli.code.cost_header", n_segments=n_sample))
    total = 0.0
    for modell in config.aktive_modelle():
        no_prices = (
            modell.preis_prompt_eur_pro_1k is None
            and modell.preis_completion_eur_pro_1k is None
        )
        if no_prices and modell.provider != "mock":
            print(t("cli.code.cost_row_unknown", model=modell.name))
        else:
            eur = costs.get(modell.name, 0.0) * n_variants
            total += eur
            print(t("cli.code.cost_row", model=modell.name, eur=f"{eur:.2f}"))
    print(t("cli.code.cost_total", eur=f"{total:.2f}"))


def cmd_stability(args: argparse.Namespace) -> int:
    """Prompt-stability module: code a subsample with paraphrased prompts."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    set_language(config.sprache)
    codebuch = load_codebuch(paths.codebuch_yaml)
    codebuch_raw = read_codebuch_raw(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        # The run codes one variant per Original + each paraphrase actually loaded
        # from the (user-editable) on-disk file, ignoring config.stabilitaet.
        # paraphrasen once that file exists. Mirror run_stability so the cost
        # preview does not undercount when the file diverges from the config value.
        para_path = paths.root / stability.PARAPHRASE_FILENAME
        if para_path.exists():
            try:
                n_variants = 1 + len(stability.load_paraphrases(para_path))
            except KodiakError:
                # Corrupt file: fall back to the config estimate; run_stability
                # re-loads it a moment later and raises the localized error.
                n_variants = 1 + config.stabilitaet.paraphrasen
        else:
            n_variants = 1 + config.stabilitaet.paraphrasen
        # Scaled pre-run estimate over the actual subsample size (skip when the
        # run only generates the paraphrase file — nothing is coded then).
        if not args.nur_erzeugen:
            if config.relevanzfilter.aktiv:
                n_avail = db.count_segments_by_relevance()["relevant"]
            else:
                n_avail = db.count_segments()
            target = args.n if args.n is not None else config.stabilitaet.subsample_n
            n_sample = min(target, n_avail) if n_avail else 0
            _print_stability_cost(config, codebuch, n_sample, n_variants)

        result = stability.run_stability(
            db,
            config,
            codebuch,
            codebuch_raw=codebuch_raw,
            env=os.environ,
            project_dir=paths.root,
            ergebnisse=paths.ergebnisse,
            n=args.n,
            force_mock=args.mock,
            nur_erzeugen=args.nur_erzeugen,
            progress=_make_progress_callback(),
            log_dir=paths.log,
        )
    finally:
        db.close()

    if not args.nur_erzeugen:
        print()  # terminate the coding progress line

    n_para = len(stability.load_paraphrases(result.paraphrase_path))
    if result.generated:
        print(
            t(
                "cli.stability.paraphrases_generated",
                n=n_para,
                pfad=result.paraphrase_path,
            )
        )
    else:
        print(
            t("cli.stability.paraphrases_loaded", n=n_para, pfad=result.paraphrase_path)
        )
    if args.nur_erzeugen:
        return 0

    print(
        t("cli.stability.sample_info", n=result.n_segments, v=len(result.varianten))
    )
    print(f"\n{t('cli.stability.result_header')}")
    for model, per_var in result.alphas.items():
        for variable, info in per_var.items():
            if info["alpha"] is None:
                print(
                    t(
                        "cli.stability.result_row_na",
                        model=model,
                        variable=variable,
                        n_units=info["n_units"],
                    )
                )
            else:
                print(
                    t(
                        "cli.stability.result_row",
                        model=model,
                        variable=variable,
                        alpha=f"{info['alpha']:.3f}",
                        n_units=info["n_units"],
                        n_varianten=info["n_varianten"],
                    )
                )
    if result.json_path is not None:
        print(f"\n{t('cli.stability.done', pfad=result.json_path)}")
    return 0


# --------------------------------------------------------------------------- #
# Parser + entry point
# --------------------------------------------------------------------------- #
def _add_project_options(parser: argparse.ArgumentParser) -> None:
    """Add the shared ``--projekt`` plus path-override options to a subparser."""
    parser.add_argument("--projekt", required=True, help=t("cli.args.projekt"))
    parser.add_argument("--config", help=t("cli.args.config"))
    parser.add_argument("--codebuch", help=t("cli.args.codebuch"))
    parser.add_argument("--db", help=t("cli.args.db"))
    parser.add_argument("--ergebnisse", help=t("cli.args.ergebnisse"))


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser with all subcommands.

    Help/description strings render in the current (startup) language, which
    :func:`main` sets before calling this function (M2_CONTRACT §0).
    """
    parser = argparse.ArgumentParser(prog="kodiak", description=t("cli.args.desc"))
    sub = parser.add_subparsers(
        dest="command", metavar=t("cli.args.metavar_befehl")
    )

    p_init = sub.add_parser("init", help=t("cli.args.init"))
    p_init.add_argument("name", help=t("cli.args.init_name"))
    p_init.set_defaults(func=cmd_init)

    p_import = sub.add_parser("import", help=t("cli.args.import"))
    _add_project_options(p_import)
    p_import.set_defaults(func=cmd_import)

    p_segment = sub.add_parser("segment", help=t("cli.args.segment"))
    _add_project_options(p_segment)
    p_segment.set_defaults(func=cmd_segment)

    p_filter = sub.add_parser("filter", help=t("cli.filter.help"))
    _add_project_options(p_filter)
    p_filter.add_argument("--mock", action="store_true", help=t("cli.args.mock"))
    p_filter.add_argument(
        "--alle", action="store_true", help=t("cli.args.filter_alle")
    )
    p_filter.set_defaults(func=cmd_filter)

    p_code = sub.add_parser("code", help=t("cli.args.code"))
    _add_project_options(p_code)
    p_code.add_argument("--mock", action="store_true", help=t("cli.args.mock"))
    p_code.add_argument(
        "--trotzdem", action="store_true", help=t("cli.args.trotzdem")
    )
    p_code.set_defaults(func=cmd_code)

    p_pilot = sub.add_parser("pilot", help=t("cli.args.pilot"))
    _add_project_options(p_pilot)
    p_pilot.add_argument("--n", type=int, default=30, help=t("cli.args.pilot_n"))
    p_pilot.add_argument(
        "--reihenfolge-test",
        dest="reihenfolge_test",
        action="store_true",
        help=t("cli.args.reihenfolge_test"),
    )
    p_pilot.add_argument("--mock", action="store_true", help=t("cli.args.mock"))
    p_pilot.set_defaults(func=cmd_pilot)

    p_review = sub.add_parser("review", help=t("cli.args.review"))
    _add_project_options(p_review)
    p_review.add_argument(
        "--import-datei", dest="import_datei", help=t("cli.args.import_datei")
    )
    p_review.add_argument("--codierer", help=t("cli.args.codierer"))
    p_review.add_argument(
        "--ersetzen", action="store_true", help=t("cli.args.ersetzen")
    )
    p_review.set_defaults(func=cmd_review)

    p_analyze = sub.add_parser("analyze", help=t("cli.args.analyze"))
    _add_project_options(p_analyze)
    p_analyze.set_defaults(func=cmd_analyze)

    p_stability = sub.add_parser("stability", help=t("cli.stability.help"))
    _add_project_options(p_stability)
    p_stability.add_argument("--mock", action="store_true", help=t("cli.args.mock"))
    p_stability.add_argument(
        "--n", type=int, default=None, help=t("cli.args.stability_n")
    )
    p_stability.add_argument(
        "--nur-erzeugen",
        dest="nur_erzeugen",
        action="store_true",
        help=t("cli.args.nur_erzeugen"),
    )
    p_stability.set_defaults(func=cmd_stability)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: parse args, load ``.env``, dispatch, map errors to exit 1."""
    # Startup language from the environment (graceful fallback for invalid
    # values); argparse help therefore renders in this language.
    set_language(os.environ.get("KODIAK_SPRACHE", "en"))

    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 1

    # Load .env: current working directory upward, then the project's own file.
    load_dotenv()
    projekt = getattr(args, "projekt", None)
    if projekt:
        env_file = resolve_project_dir(projekt) / ".env"
        if env_file.exists():
            load_dotenv(env_file, override=False)

    try:
        return func(args)
    except KodiakError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
