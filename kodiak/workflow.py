"""Workflow orchestration shared by the CLI and the Streamlit UI.

The ``cmd_*`` handlers in :mod:`kodiak.cli` and the dashboard cards in the
Streamlit UI both drive the same pipeline (import → segment → code → analyze).
That orchestration lives here so it has exactly one implementation and one set
of behaviors. These functions:

* never print and never import streamlit (worker threads only touch plain data);
* raise :class:`~kodiak.config.KodiakError` subclasses on failure;
* build localized user-facing strings (report titles, warnings) via
  :func:`kodiak.i18n.t` at call time, so the caller's active language wins;
* receive an already-open :class:`~kodiak.db.Database` and never close it — the
  caller owns the connection lifecycle.

See docs/dev/M2_CONTRACT.md §3 (this module's contract) and
docs/dev/M1_CONTRACT.md §6 items 1/8/9/11 (the binding analyze/coding semantics
these functions preserve verbatim).
"""

from __future__ import annotations

import csv
import json
import math
import random
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kodiak import relevance
from kodiak.coding import CodingProgress, run_coding
from kodiak.config import (
    RELEVANZ_VARIABLE,
    Codebuch,
    Config,
    KodiakError,
    KonfigurationsFehler,
    dump_codebuch_yaml,
    dump_config_yaml,
    permute_codebuch,
)
from kodiak.db import Database
from kodiak.export import export_all
from kodiak.i18n import t
from kodiak.importers import get_importer
from kodiak.prompts import prompt_version_hash, render_template_text
from kodiak.reliability import (
    AlphaResult,
    ConfusionResult,
    ReliabilityReport,
    confusion_matrix,
    confusion_report,
    reliability_report,
)
from kodiak.segmenter import segment, warne_lange_segmente


# Deterministic seed for the review/pilot sampling RNG (reproducible check lists
# and per-coder orders). Public so the UI shares exactly the CLI's draw.
REVIEW_SEED = 12345


# --------------------------------------------------------------------------- #
# Result dataclasses (returned to the CLI / UI, never printed here)
# --------------------------------------------------------------------------- #
@dataclass
class ImportResult:
    n_new: int
    n_skipped: int


@dataclass
class SegmentResult:
    n_segments: int
    n_documents: int
    long_segments: list[tuple[str, int]]  # (document source_id, segment position)


@dataclass
class CodeResult:
    stats: dict[str, dict]  # run_coding return value, verbatim
    paused: bool  # any model ended with status='error'
    prompt_version_id: int


@dataclass
class AnalyzeResult:
    reports: list[tuple[str, "ReliabilityReport"]]  # (localized title, report)
    warnings: list[str]  # localized, in emission order
    export_paths: list[Path]  # datensatz*.csv + reliabilitaet.json
    prompt_version_id: int
    used_fallback_version: bool  # True when latest_prompt_version fallback hit
    # M3 additions (defaults keep existing constructions valid):
    confusion: list[ConfusionResult] = field(default_factory=list)
    report_html: Path | None = None  # ergebnisse/reliabilitaet.html
    document_reports: list[Path] = field(default_factory=list)
    # M4 additions:
    fn_schaetzung: dict | None = None  # relevance-filter false-negative estimate
    zeitreihe_pfad: Path | None = None  # ergebnisse/zeitreihe.csv (None if disabled)
    methodenbericht_pfad: Path | None = None  # ergebnisse/methodenbericht.md


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #
def _document_has_segments(db: Database, document_id: int) -> bool:
    """True if the given document already has at least one segment."""
    row = db._conn.execute(
        "SELECT 1 FROM segments WHERE document_id = ? LIMIT 1", (document_id,)
    ).fetchone()
    return row is not None


def _resolve_pv(db: Database, codebuch_raw: str) -> tuple[int | None, bool]:
    """Resolve the prompt version to analyze against (M1_CONTRACT §6.11).

    Prefer the prompt version whose hash matches the CURRENTLY active codebook,
    so that a codebook *revert* reports on the codebook the user is actually
    using rather than merely the most recently created version (``MAX(id)``).
    Falls back to :meth:`Database.latest_prompt_version_id` when the active
    codebook has not been coded yet.

    Returns ``(pv_id, matched_active)``: ``matched_active`` is ``True`` when a
    prompt version for the active codebook exists. ``pv_id`` is ``None`` only
    when no prompt version exists at all (nothing coded yet).

    The fallback is scoped to the fixed system-prompt skeleton
    (``render_template_text``), so a paraphrase version from the prompt-stability
    module (plan §8.9) — coded with a different scaffold — is never analyzed as
    if it were the main coding.
    """
    latest = db.latest_prompt_version_id(template_text=render_template_text())
    if latest is None:
        return None, False
    active_hash = prompt_version_hash(render_template_text(), codebuch_raw)
    row = db._conn.execute(
        "SELECT id FROM prompt_versions WHERE hash = ?", (active_hash,)
    ).fetchone()
    if row is not None:
        return int(row["id"]), True
    return latest, False


def _n_segmente(segment_ids: set[int] | None, db: Database) -> int:
    """Size of the analyzed segment set (whole corpus when ``segment_ids`` None)."""
    return db.count_segments() if segment_ids is None else len(segment_ids)


def _human_codings_exist(db: Database, prompt_version_id: int) -> bool:
    """True if any human coding exists for the given prompt version."""
    row = db._conn.execute(
        "SELECT 1 FROM codings c JOIN coders co ON c.coder_id = co.id "
        "WHERE c.prompt_version_id = ? AND co.type = 'human' LIMIT 1",
        (prompt_version_id,),
    ).fetchone()
    return row is not None


def _read_strata(ergebnisse: Path) -> tuple[set[int], set[int], set[int]]:
    """Return ``(zufall_ids, dissens_ids, gefiltert_ids)`` from ``pruefliste.csv``.

    Only the exact ``zufall``/``dissens``/``gefiltert`` stratum values are
    accepted; any other value (including an empty cell) aborts with a localized
    error, so a non-random unit can never silently fall into the reportable set
    reported as representative (M1_CONTRACT §6.9, plan §8.7).
    """
    import pandas as pd

    pruefliste = ergebnisse / "pruefliste.csv"
    if not pruefliste.exists():
        return set(), set(), set()
    frame = pd.read_csv(
        pruefliste, dtype=str, keep_default_na=False, encoding="utf-8"
    )
    if "segment_id" not in frame.columns or "stratum" not in frame.columns:
        return set(), set(), set()
    zufall: set[int] = set()
    dissens: set[int] = set()
    gefiltert: set[int] = set()
    for i, record in enumerate(frame.to_dict(orient="records"), start=1):
        raw = str(record["segment_id"]).strip()
        if not raw:
            continue
        try:
            sid = int(raw)
        except ValueError:
            continue
        stratum = str(record["stratum"]).strip()
        if stratum == "zufall":
            zufall.add(sid)
        elif stratum == "dissens":
            dissens.add(sid)
        elif stratum == "gefiltert":
            gefiltert.add(sid)
        else:
            raise KonfigurationsFehler(
                t("cli.review.invalid_stratum", i=i, sid=sid, stratum=stratum)
            )
    return zufall, dissens, gefiltert


def _write_run_snapshots(config: Config, codebuch: Codebuch, log_dir: Path) -> None:
    """Archive verbatim config/codebook snapshots for one run (plan §8.8/§9).

    Writes ``log/config_<UTC-Zeitstempel>.yaml`` and
    ``log/codebuch_<UTC-Zeitstempel>.yaml`` (timestamp ``YYYYMMDDTHHMMSSZ``, one
    pair per ``run_code``/``run_filter`` invocation). Shared by both entry points
    so the audit trail is identical regardless of the pipeline stage.
    """
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (log_dir / f"config_{ts}.yaml").write_text(
        dump_config_yaml(config), encoding="utf-8"
    )
    (log_dir / f"codebuch_{ts}.yaml").write_text(
        dump_codebuch_yaml(codebuch), encoding="utf-8"
    )


def _wilson_ci(k: int, n: int, *, z: float = 1.959964) -> tuple[float, float]:
    """Wilson score 95 % confidence interval for a binomial proportion.

    ``k`` successes in ``n`` trials; the Wilson interval (not the normal
    approximation) is used because the false-negative sample is small (~30) with
    a small expected proportion (M4_CONTRACT §5). Returns ``(low, high)`` clamped
    to ``[0, 1]``; ``(0.0, 0.0)`` for ``n == 0``.
    """
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2 * n)) / denom
    margin = (z / denom) * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    return (low, high)


def _false_negative_estimate(
    db: Database,
    *,
    prompt_version_id: int,
    gefiltert_ids: set[int],
    n_verworfen: int,
) -> dict | None:
    """Estimate the relevance filter's false-negative rate from human judgments.

    Over the ``gefiltert`` stratum ids, collect human ``_relevanz`` codings under
    ``prompt_version_id``; per segment take the MAJORITY vote (tie → relevant, the
    conservative choice). ``fn_quote = n_relevant_laut_mensch / n_bewertet`` with a
    Wilson 95 % CI. Returns ``None`` when no human ``_relevanz`` judgment exists on
    the stratum (M4_CONTRACT §1.8). The reserved ``_relevanz`` variable never
    enters any alpha/agreement computation — it is read only here.
    """
    if not gefiltert_ids:
        return None
    human_ids = {int(c["id"]) for c in db.list_coders(type="human")}
    if not human_ids:
        return None
    # segment_id -> list of relevance judgments ("1"/"0") across human coders.
    per_segment: dict[int, list[str]] = defaultdict(list)
    codierer: set[int] = set()
    for c in db.iter_codings(prompt_version_id=prompt_version_id, valid=True):
        if c["variable"] != RELEVANZ_VARIABLE:
            continue
        if int(c["repeat_index"]) != 0:
            continue
        cid = int(c["coder_id"])
        if cid not in human_ids:
            continue
        sid = int(c["segment_id"])
        if sid not in gefiltert_ids:
            continue
        per_segment[sid].append(c["value"])
        codierer.add(cid)

    if not per_segment:
        return None

    n_bewertet = len(per_segment)
    n_relevant_laut_mensch = 0
    for values in per_segment.values():
        n_rel = sum(1 for v in values if v == "1")
        n_irrel = sum(1 for v in values if v == "0")
        # Majority; a tie is resolved conservatively toward "relevant".
        if n_rel >= n_irrel:
            n_relevant_laut_mensch += 1
    fn_quote = n_relevant_laut_mensch / n_bewertet
    ci_low, ci_high = _wilson_ci(n_relevant_laut_mensch, n_bewertet)
    return {
        "n_verworfen": n_verworfen,
        "n_stichprobe": len(gefiltert_ids),
        "n_bewertet": n_bewertet,
        "n_relevant_laut_mensch": n_relevant_laut_mensch,
        "fn_quote": fn_quote,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "n_codierer": len(codierer),
    }


def _report_to_dict(
    report: ReliabilityReport, *, segment_set: str, n_segmente: int
) -> dict:
    """Serialize a :class:`ReliabilityReport` into a plain JSON-safe dict.

    ``segment_set`` (``'zufallsstichprobe'`` | ``'gesamter_korpus'`` |
    ``'zufall_und_dissens'``) records which segment set the block was actually
    computed over, and ``n_segmente`` its size, so the JSON can never be read as
    a random-sample figure when it was in fact a full-corpus computation. These
    are schema-vocabulary identifiers (M2_CONTRACT §0) and stay German.
    """

    def _var(r: AlphaResult) -> dict:
        return {
            "messniveau": r.messniveau,
            "alpha": r.alpha,
            "n_units": r.n_units,
            "n_coders": r.n_coders,
            "percent_agreement": r.percent_agreement,
            "ci_low": r.ci_low,
            "ci_high": r.ci_high,
        }

    return {
        "scope": report.scope,
        "coder_group": report.coder_group,
        "segment_set": segment_set,
        "n_segmente": n_segmente,
        "coder_names": {str(k): v for k, v in report.coder_names.items()},
        "variablen": {name: _var(r) for name, r in report.per_variable.items()},
    }


# --------------------------------------------------------------------------- #
# Public workflow functions
# --------------------------------------------------------------------------- #
def run_import(db: Database, config: Config, *, project_dir: Path) -> ImportResult:
    """Import documents from the configured importer into the database.

    Raises :class:`KonfigurationsFehler` when no data source is configured
    (``config.import_`` is ``None``) — a wizard-resumable config may not have
    reached the data-source step yet (M2_CONTRACT §2.2/§3).
    """
    if config.import_ is None:
        raise KonfigurationsFehler(t("error.config.importer_missing"))
    importer = get_importer(config.import_.importer)

    n_new = 0
    n_total = 0
    for doc in importer.load(config.import_.params, project_dir=project_dir):
        before = db.count_documents()
        db.insert_document(
            source_id=doc.source_id,
            title=doc.title,
            date=doc.date,
            text=doc.text,
            meta=doc.meta,
        )
        if db.count_documents() > before:
            n_new += 1
        n_total += 1
    return ImportResult(n_new=n_new, n_skipped=n_total - n_new)


def run_segment(db: Database, config: Config) -> SegmentResult:
    """Segment every not-yet-segmented document per the configured strategy.

    Long-segment warnings are collected as ``(source_id, position)`` pairs and
    returned; the caller decides how to surface them.
    """
    seg_cfg = config.segmentierung

    n_segments = 0
    n_docs = 0
    long_segments: list[tuple[str, int]] = []
    for doc in db.iter_documents():
        document_id = int(doc["id"])
        if _document_has_segments(db, document_id):
            continue
        segs = segment(
            doc["text"],
            seg_cfg.strategie,
            min_zeichen=seg_cfg.min_zeichen,
            regex=seg_cfg.regex,
        )
        for pos in warne_lange_segmente(segs):
            long_segments.append((doc["source_id"], pos))
        db.insert_segments(document_id, segs)
        n_segments += len(segs)
        n_docs += 1
    return SegmentResult(
        n_segments=n_segments, n_documents=n_docs, long_segments=long_segments
    )


def ensure_prompt_version(db: Database, codebuch_raw: str) -> int:
    """Get-or-create the prompt version for the given raw codebook text.

    The version is keyed by the hash of the fixed prompt skeleton plus the
    verbatim codebook YAML (M1_CONTRACT §1.6), so it is stable across reloads
    and shared by coding and analysis.
    """
    template = render_template_text()
    pv_hash = prompt_version_hash(template, codebuch_raw)
    return db.get_or_create_prompt_version(
        hash=pv_hash, template_text=template, codebook_yaml=codebuch_raw
    )


def run_filter(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    env: Mapping[str, str],
    progress: Callable[["relevance.FilterProgress"], None] | None = None,
    force_mock: bool = False,
    alle: bool = False,
    log_dir: Path | None = None,
) -> "relevance.FilterResult":
    """Run the two-stage relevance filter (thin delegate to :mod:`kodiak.relevance`).

    Before a real (non-resume-empty) run and when ``log_dir`` is given, the
    config/codebook snapshots are archived via :func:`_write_run_snapshots` (the
    JSONL audit log itself is written by :func:`relevance.run_relevance_filter`,
    to which ``log_dir`` is forwarded). A resume with nothing left to decide
    writes no snapshot. Errors (invalid filter config, empty corpus, provider
    abort) propagate as :class:`KodiakError`/:class:`KonfigurationsFehler`.
    """
    if log_dir is not None:
        # Validate first so an unusable filter config never leaves a snapshot.
        relevance.validate_filter_config(config)
        counts = db.count_segments_by_relevance()
        total = counts["relevant"] + counts["irrelevant"] + counts["offen"]
        if total > 0 and (alle or counts["offen"] > 0):
            _write_run_snapshots(config, codebuch, log_dir)
    return relevance.run_relevance_filter(
        db,
        config,
        codebuch,
        env=env,
        progress=progress,
        force_mock=force_mock,
        alle=alle,
        log_dir=log_dir,
    )


def run_code(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    codebuch_raw: str,
    env: Mapping[str, str],
    progress: Callable[[CodingProgress], None] | None = None,
    force_mock: bool = False,
    log_dir: Path | None = None,
) -> CodeResult:
    """Code all segments with every active model (resume-safe passthrough).

    Raises :class:`KonfigurationsFehler` when no active model is configured. The
    check runs on ``config.aktive_modelle()`` regardless of ``force_mock`` (a
    mock run codes the models it mocks). ``env``, ``progress`` and ``force_mock``
    are forwarded to :func:`kodiak.coding.run_coding` verbatim. When ``log_dir``
    is set (callers pass ``project_paths(...).log``) the config/codebook snapshots
    are archived and per-call raw responses are logged via ``run_coding``.
    """
    if not config.aktive_modelle():
        raise KonfigurationsFehler(t("error.config.no_active_models"))
    pv_id = ensure_prompt_version(db, codebuch_raw)
    if log_dir is not None:
        _write_run_snapshots(config, codebuch, log_dir)
    stats = run_coding(
        db,
        config,
        codebuch,
        prompt_version_id=pv_id,
        env=env,
        progress=progress,
        force_mock=force_mock,
        log_dir=log_dir,
    )
    paused = any(
        s.get("n_provider_fehler", 0) > 0 or s.get("fehler") for s in stats.values()
    )
    return CodeResult(stats=stats, paused=paused, prompt_version_id=pv_id)


def run_analyze(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    codebuch_raw: str,
    ergebnisse: Path,
    html_reports: bool = True,
    project_dir: Path | None = None,
) -> AnalyzeResult:
    """Compute reliability (reportable/diagnostic + human), export, write JSON.

    Preserves every M1_CONTRACT §6.9/§6.11 behavior:

    * the prompt version is resolved via the hash of the *active* codebook,
      falling back to the latest version with a warning (``used_fallback_version``);
    * the reportable human-vs-LLM block is computed **strictly** over
      ``stratum=='zufall'`` ids and skipped (with a warning) when none exist;
    * the human block additionally requires human codings under the analyzed
      prompt version;
    * ``reliabilitaet.json`` keeps its unchanged M1 shape (incl. ``segment_set``
      / ``n_segmente`` labelling);
    * ``export_all`` writes the datasets.

    All warnings are localized strings in :attr:`AnalyzeResult.warnings` (emission
    order); the caller decides where to show them. LLM×LLM reliability is only
    ever presented as consistency between models — never as a human block.
    """
    pv_id, matched_active = _resolve_pv(db, codebuch_raw)
    if pv_id is None:
        raise KonfigurationsFehler(t("cli.analyze.no_codings"))

    warnings: list[str] = []
    if not matched_active:
        # The active codebook was never coded; the latest version is analyzed.
        warnings.append(t("cli.analyze.warn_old_version"))

    zufall_ids, dissens_ids, gefiltert_ids = _read_strata(ergebnisse)
    reportable_ids = zufall_ids or None
    diagnostic_ids = (zufall_ids | dissens_ids) or None

    reports: list[tuple[str, ReliabilityReport]] = []
    summary: dict[str, Any] = {"prompt_version_id": pv_id}

    # --- LLM-only: the random sample if one exists, else the whole corpus. ---
    if zufall_ids:
        llm_label = t("cli.analyze.title_random_sample")
        llm_segment_set = "zufallsstichprobe"
    else:
        llm_label = t("cli.analyze.title_full_corpus")
        llm_segment_set = "gesamter_korpus"
    reportable = reliability_report(
        db,
        codebuch,
        prompt_version_id=pv_id,
        segment_ids=reportable_ids,
        coder_types=["llm"],
        scope="reportable",
    )
    reports.append(
        (t("cli.analyze.title_reportable_llm", llm_label=llm_label), reportable)
    )
    summary["reportable_llm"] = _report_to_dict(
        reportable,
        segment_set=llm_segment_set,
        n_segmente=_n_segmente(reportable_ids, db),
    )

    diagnostic = reliability_report(
        db,
        codebuch,
        prompt_version_id=pv_id,
        segment_ids=diagnostic_ids,
        coder_types=["llm"],
        scope="diagnostic",
    )
    reports.append((t("cli.analyze.title_diagnostic"), diagnostic))
    summary["diagnostic_llm"] = _report_to_dict(
        diagnostic,
        segment_set=(
            "zufall_und_dissens" if diagnostic_ids is not None else "gesamter_korpus"
        ),
        n_segmente=_n_segmente(diagnostic_ids, db),
    )

    # --- Human-vs-LLM: STRICTLY the random sample, never the full corpus. ---
    human_report: ReliabilityReport | None = None
    if not _human_codings_exist(db, pv_id):
        if db.list_coders(type="human"):
            # Human coders exist only under an older prompt version.
            warnings.append(t("cli.analyze.warn_human_old_version"))
        else:
            # No human countersample at all — the most common no-human case. The
            # docs (methode.md, plan §15 #10) promise analyze warns here.
            warnings.append(t("cli.analyze.warn_no_human_codings"))
    else:
        if not zufall_ids:
            # Without a random sample a reportable human-vs-LLM figure would be
            # computed over the whole corpus (mixing in dissent-only rows) —
            # never present that as reportable (CLAUDE.md, plan §8.7).
            warnings.append(t("cli.analyze.warn_no_random_sample"))
        else:
            human_report = reliability_report(
                db,
                codebuch,
                prompt_version_id=pv_id,
                segment_ids=zufall_ids,
                coder_types=["llm", "human"],
                scope="reportable",
            )
            reports.append((t("cli.analyze.title_reportable_human"), human_report))
            summary["reportable_human_vs_llm"] = _report_to_dict(
                human_report, segment_set="zufallsstichprobe", n_segmente=len(zufall_ids)
            )

    # --- M4: relevance-filter false-negative estimate (filter active only). ---
    # Reads ONLY the reserved ``_relevanz`` variable on the ``gefiltert`` stratum;
    # this variable is never a codebook variable, so it can never enter any of the
    # alpha/agreement blocks above (reliability_report iterates codebuch.variablen).
    filter_aktiv = bool(config.relevanzfilter and config.relevanzfilter.aktiv)
    fn_schaetzung: dict | None = None
    if filter_aktiv:
        n_verworfen = db.count_segments_by_relevance()["irrelevant"]
        fn_schaetzung = _false_negative_estimate(
            db,
            prompt_version_id=pv_id,
            gefiltert_ids=gefiltert_ids,
            n_verworfen=n_verworfen,
        )
        summary["filter_validierung"] = {
            "aktiv": True,
            "schaetzung": fn_schaetzung,
        }

    exported = export_all(
        db, config, codebuch, prompt_version_id=pv_id, out_dir=ergebnisse
    )

    # --- M5: optional prompt-stability results (plan §8.9). Strictly optional: --
    # present only when a stability run wrote ``stabilitaet.json``. Loaded into
    # the summary (and thus reliabilitaet.json) and passed to both report
    # renderers; a missing/corrupt file leaves no key and no section (diagnostic).
    stab_path = ergebnisse / "stabilitaet.json"
    if stab_path.exists():
        try:
            summary["prompt_stabilitaet"] = json.loads(
                stab_path.read_text(encoding="utf-8")
            )
        except (ValueError, OSError):
            pass  # a corrupt stability file must never break analyze

    ergebnisse.mkdir(parents=True, exist_ok=True)
    json_path = ergebnisse / "reliabilitaet.json"
    json_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # --- M4: optional time aggregation (independent of html_reports; §1.6). ---
    # ``zeiteinheit == "keine"`` short-circuits to (None, []) inside aggregate,
    # so the date-free minimal path never gains a ``zeitreihe.csv`` (AC #8).
    from kodiak.aggregate import export_timeseries

    zeitreihe_pfad, ts_warnings = export_timeseries(
        db,
        config,
        codebuch,
        prompt_version_id=pv_id,
        project_dir=Path(project_dir) if project_dir is not None else ergebnisse.parent,
        out_dir=ergebnisse,
    )
    warnings.extend(ts_warnings)

    # --- M3: confusion matrix (Human×LLM), few-humans warning, HTML reports. ---
    coder_stats = db.coding_stats_by_coder(prompt_version_id=pv_id)
    human_ids = [int(r["coder_id"]) for r in coder_stats if r["type"] == "human"]
    llm_ids = [int(r["coder_id"]) for r in coder_stats if r["type"] == "llm"]

    # Confusion only when reportable Human×LLM is defined: human codings under the
    # analyzed pv AND a random sample exists (mirrors the human-block condition).
    confusion: list[ConfusionResult] = []
    if zufall_ids and _human_codings_exist(db, pv_id):
        confusion = confusion_report(
            db,
            codebuch,
            prompt_version_id=pv_id,
            ref_coder_ids=human_ids,
            pred_coder_ids=llm_ids,
            segment_ids=zufall_ids,
            ref_label=t("report.mensch"),
        )

    # A single human coder is reportable but weaker to interpret (AC#11 caveat).
    if len(human_ids) == 1:
        warnings.append(t("workflow.analyze.warn_few_humans"))

    report_html: Path | None = None
    document_reports: list[Path] = []
    methodenbericht_pfad: Path | None = None
    if html_reports:
        # Import lazily: the reports module is a peer M3 build; keeping the import
        # inside this branch keeps this module importable while it is unfinished.
        from kodiak import reports as _reports

        bereich = (
            t("report.bereich.zufallsstichprobe")
            if zufall_ids
            else t("report.bereich.gesamter_korpus")
        )
        blocks = [
            _reports.ReliabilityBlock(
                titel=t("report.block.llm", bereich=bereich),
                hinweis=t("report.block.hinweis_konsistenz"),
                report=reportable,
            ),
            _reports.ReliabilityBlock(
                titel=t("report.block.llm_diagnostisch"),
                hinweis=t("report.block.hinweis_konsistenz"),
                report=diagnostic,
            ),
        ]
        if human_report is not None:
            blocks.append(
                _reports.ReliabilityBlock(
                    titel=t("report.block.mensch_llm"),
                    hinweis=None,
                    report=human_report,
                )
            )

        pv_row = db._conn.execute(
            "SELECT hash FROM prompt_versions WHERE id = ?", (pv_id,)
        ).fetchone()
        pv_hash = pv_row["hash"] if pv_row is not None else ""
        fn_hint = bool(config.relevanzfilter and config.relevanzfilter.aktiv)

        report_html = _reports.render_reliability_report(
            config=config,
            codebuch=codebuch,
            blocks=blocks,
            confusion=confusion,
            coder_stats=coder_stats,
            n_segments=db.count_segments(),
            prompt_version_hash=pv_hash,
            warnings=warnings,
            fn_hint=fn_hint,
            fn_schaetzung=fn_schaetzung,
            prompt_stabilitaet=summary.get("prompt_stabilitaet"),
            out_path=ergebnisse / "reliabilitaet.html",
        )
        document_reports = _reports.render_all_document_reports(
            db, config, codebuch, prompt_version_id=pv_id, out_dir=ergebnisse
        )

        # M4 extended methods report (independent of zeiteinheit); the sample
        # info is None when no Prüfliste was drawn (so the report shows the
        # explicit missing-sample hint, AC #12).
        sample_info: dict | None = None
        if (ergebnisse / "pruefliste.csv").exists():
            sample_info = {
                "n_zufall": len(zufall_ids),
                "n_dissens": len(dissens_ids),
                "n_gefiltert": len(gefiltert_ids),
            }
        methodenbericht_pfad = _reports.render_methods_report(
            db,
            config,
            codebuch,
            prompt_version_id=pv_id,
            analyze_summary=summary,
            sample_info=sample_info,
            fn_schaetzung=fn_schaetzung,
            zeitreihe_pfad=zeitreihe_pfad,
            out_dir=ergebnisse,
        )

    return AnalyzeResult(
        reports=reports,
        warnings=warnings,
        export_paths=[*exported, json_path],
        prompt_version_id=pv_id,
        used_fallback_version=not matched_active,
        confusion=confusion,
        report_html=report_html,
        document_reports=document_reports,
        fn_schaetzung=fn_schaetzung,
        zeitreihe_pfad=zeitreihe_pfad,
        methodenbericht_pfad=methodenbericht_pfad,
    )


# --------------------------------------------------------------------------- #
# Review sampling & Prüfliste (moved from cli.py; shared by CLI + blind UI)
# --------------------------------------------------------------------------- #
@dataclass
class ReviewItem:
    """One sampled unit for manual coding, with the stratum it was drawn into."""

    segment_id: int
    stratum: str  # "zufall" | "dissens" | "gefiltert"


@dataclass
class SampleResult:
    """Outcome of drawing the review sample (Prüfliste written to disk)."""

    items: list[ReviewItem]
    path: Path  # ergebnisse/pruefliste.csv
    n_zufall: int
    n_dissens: int
    warnings: list[str]  # localized, display-ready
    # M4: size of the ``gefiltert`` stratum (0 unless the filter discarded any).
    n_gefiltert: int = 0


def _dissent_segments(db: Database, prompt_version_id: int) -> set[int]:
    """Segment ids where the LLM coders disagree on at least one variable."""
    llm_coder_ids = {int(r["id"]) for r in db.list_coders(type="llm")}
    values: dict[tuple[int, str], set[str | None]] = defaultdict(set)
    for c in db.iter_codings(prompt_version_id=prompt_version_id, valid=True):
        if int(c["repeat_index"]) != 0:
            continue
        if int(c["coder_id"]) not in llm_coder_ids:
            continue
        values[(int(c["segment_id"]), c["variable"])].add(c["value"])
    return {seg for (seg, _var), vals in values.items() if len(vals) >= 2}


def _stratified_sample(
    segments: list, pct: float, rng: random.Random, *, k: int | None = None
) -> list:
    """Draw a stratified random sample (by month of ``date``, else simple).

    Uses **largest-remainder (Hare) apportionment**: the total sample size is
    computed once over the whole corpus, then distributed across the monthly
    strata as ``floor(quota)`` plus the remaining seats handed to the strata with
    the largest fractional remainder (deterministic tie-break by stratum key
    order). This keeps the overall sample size regardless of how the dates
    partition the corpus — per-stratum ``round`` would collapse many small
    monthly strata to 0 and shrink the reportable sample several-fold. A date-less
    corpus is a single stratum, so this behaves exactly like a simple random draw.

    ``k`` overrides the target size (used to honour ``stichprobe_min_n``); when it
    is ``None`` the size is ``round(N*pct/100)`` (min 1 if ``pct > 0``), the M1
    behaviour preserved byte-for-byte for the positional call.
    """
    if not segments:
        return []
    total_n = len(segments)
    if k is None:
        if pct <= 0:
            return []
        k_total = max(0, min(total_n, round(total_n * pct / 100.0)))
        # Guarantee at least one drawn unit when a positive quota was requested.
        if k_total == 0:
            k_total = 1
    else:
        k_total = max(0, min(total_n, k))
    if k_total == 0:
        return []

    has_dates = any(s["date"] for s in segments)
    if has_dates:
        groups: dict[str, list] = defaultdict(list)
        for s in segments:
            key = s["date"][:7] if s["date"] else "ohne-datum"
            groups[key].append(s)
    else:
        groups = {"alle": list(segments)}

    keys = sorted(groups)
    quotas = {key: len(groups[key]) * k_total / total_n for key in keys}
    alloc = {key: int(quotas[key] // 1) for key in keys}
    remaining = k_total - sum(alloc.values())
    # Hand out the leftover seats by largest fractional remainder; ties resolved
    # by stratum key order so the draw is fully deterministic under the seed.
    by_remainder = sorted(keys, key=lambda key: (-(quotas[key] - alloc[key]), key))
    for key in by_remainder[:remaining]:
        alloc[key] += 1

    selected: list = []
    for key in keys:
        n = alloc[key]
        if n > 0:
            grp = sorted(groups[key], key=lambda s: int(s["id"]))
            selected.extend(rng.sample(grp, n))
    return selected


def draw_review_sample(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    ergebnisse: Path,
    seed: int = REVIEW_SEED,
    codebuch_raw: str | None = None,
) -> SampleResult:
    """Draw the manual-coding sample and write ``ergebnisse/pruefliste.csv``.

    Extends the M1 stratified draw with ``stichprobe_min_n``: the drawn random
    sample size is ``k = min(N, max(k_pct, stichprobe_min_n))`` where
    ``k_pct = round(N*pct/100)`` (min 1 when ``pct > 0``). A ``k`` of 0 raises
    :class:`KodiakError`. Dissent rows (when configured) are appended as a second
    stratum. The returned ``warnings`` are localized, display-ready strings.

    When ``config.relevanzfilter.aktiv`` (M4):

    * the ``zufall`` stratum draws from **relevant segments only** (the coded
      population); the run is refused while any segment is still undecided
      (``offen > 0`` → ``filter_ausstehend``);
    * a third ``gefiltert`` stratum samples the discarded (``relevant = 0``)
      segments for the false-negative estimate, sized
      ``k_gef = min(n_irrelevant, max(round(n_irrelevant * gefiltert_prozent/100),
      gefiltert_min_n))`` (Hare apportionment, same helper as ``zufall``);
    * the check list gains a ``_relevanz`` column (always empty on write).
    """
    import pandas as pd

    var_names = codebuch.variablen_namen()
    filter_aktiv = bool(config.relevanzfilter and config.relevanzfilter.aktiv)

    if filter_aktiv:
        counts = db.count_segments_by_relevance()
        if counts["offen"] > 0:
            raise KodiakError(
                t("error.coding.filter_ausstehend", n=counts["offen"])
            )
        segments = list(db.iter_segments_with_document(relevanz="relevant"))
    else:
        segments = list(db.iter_segments_with_document())
    n_total = len(segments)

    pct = config.pruefung.stichprobe_prozent
    min_n = config.pruefung.stichprobe_min_n
    k_pct = round(n_total * pct / 100.0)
    if pct > 0:
        k_pct = max(1, k_pct)
    k = min(n_total, max(k_pct, min_n))

    rng = random.Random(seed)
    sampled = _stratified_sample(segments, pct, rng, k=k) if k > 0 else []
    sampled_ids = {int(s["id"]) for s in sampled}

    dissent_ids: set[int] = set()
    if config.pruefung.dissens_faelle_einschliessen:
        # Scope dissent to the ACTIVE codebook's prompt version (same resolution
        # as run_analyze), so it is measured on the main coding — never on a
        # paraphrase version (stability module, plan §8.9) nor on the permuted
        # category-order pilot version (reihenfolge test, same skeleton but a
        # different codebook). Fall back to the latest fixed-skeleton version
        # when no active codebook hash is available (legacy callers).
        if codebuch_raw is not None:
            pv_id, _ = _resolve_pv(db, codebuch_raw)
        else:
            pv_id = db.latest_prompt_version_id(template_text=render_template_text())
        if pv_id is not None:
            dissent_ids = _dissent_segments(db, pv_id) - sampled_ids

    # M4 gefiltert stratum: a random sample of the discarded segments. Uses the
    # same RNG (so the draw is deterministic under the seed) and the same Hare
    # apportionment over month strata as the reportable sample.
    gefiltert_segments: list = []
    gefiltert_ids: set[int] = set()
    if filter_aktiv:
        n_irrelevant = counts["irrelevant"]
        if n_irrelevant > 0:
            gef_pool = list(db.iter_segments_with_document(relevanz="irrelevant"))
            gef_pct = config.pruefung.gefiltert_prozent
            gef_min_n = config.pruefung.gefiltert_min_n
            k_gef = min(
                n_irrelevant, max(round(n_irrelevant * gef_pct / 100.0), gef_min_n)
            )
            gefiltert_segments = (
                _stratified_sample(gef_pool, gef_pct, rng, k=k_gef)
                if k_gef > 0
                else []
            )
            gefiltert_ids = {int(s["id"]) for s in gefiltert_segments}

    if k == 0 and not dissent_ids and not gefiltert_ids:
        # Nothing to review at all: no random sample (stichprobe_prozent /
        # stichprobe_min_n both 0), no dissent rows and no discarded sample.
        raise KodiakError(t("error.workflow.stichprobe_leer"))

    seg_by_id = {int(s["id"]): s for s in segments}
    for s in gefiltert_segments:
        seg_by_id[int(s["id"])] = s

    def _row(seg, stratum: str) -> dict:
        row = {
            "segment_id": int(seg["id"]),
            "document_id": int(seg["document_id"]),
            "source_id": seg["source_id"],
            "datum": seg["date"],
            "text": seg["text"],
            "stratum": stratum,
        }
        for v in var_names:
            row[v] = ""
        # ``_relevanz`` is written empty; humans fill it during blind coding.
        row[RELEVANZ_VARIABLE] = ""
        row["codierer"] = ""
        return row

    rows: list[dict] = []
    for sid in sorted(sampled_ids):
        rows.append(_row(seg_by_id[sid], "zufall"))
    for sid in sorted(dissent_ids):
        rows.append(_row(seg_by_id[sid], "dissens"))
    for sid in sorted(gefiltert_ids):
        rows.append(_row(seg_by_id[sid], "gefiltert"))

    columns = (
        ["segment_id", "document_id", "source_id", "datum", "text", "stratum"]
        + var_names
        + [RELEVANZ_VARIABLE, "codierer"]
    )
    ergebnisse.mkdir(parents=True, exist_ok=True)
    out_path = ergebnisse / "pruefliste.csv"
    pd.DataFrame(rows, columns=columns).to_csv(
        out_path, index=False, encoding="utf-8", sep=","
    )

    warnings: list[str] = []
    if k > 0:
        for var in codebuch.variablen:
            n_cat = len(var.kategorien)
            if n_cat and k // n_cat < 20:
                warnings.append(
                    t(
                        "workflow.review.warn_small_cells",
                        variable=var.name,
                        n=k,
                        erwartet=k // n_cat,
                        kategorien=n_cat,
                    )
                )
    if min_n > n_total:
        warnings.append(
            t("workflow.review.warn_min_n_capped", min_n=min_n, n=n_total)
        )
    if len(db.list_coders(type="human")) < 2:
        warnings.append(t("workflow.review.warn_few_humans"))

    items = (
        [ReviewItem(segment_id=sid, stratum="zufall") for sid in sorted(sampled_ids)]
        + [ReviewItem(segment_id=sid, stratum="dissens") for sid in sorted(dissent_ids)]
        + [
            ReviewItem(segment_id=sid, stratum="gefiltert")
            for sid in sorted(gefiltert_ids)
        ]
    )
    return SampleResult(
        items=items,
        path=out_path,
        n_zufall=len(sampled_ids),
        n_dissens=len(dissent_ids),
        warnings=warnings,
        n_gefiltert=len(gefiltert_ids),
    )


def load_review_sample(ergebnisse: Path) -> list[ReviewItem]:
    """Read ``pruefliste.csv`` into :class:`ReviewItem` list (file order).

    A missing file raises :class:`KodiakError`. An unknown stratum value aborts
    (M1 amendment 9: a non-random unit must never silently enter the reportable
    set), matching the strict parsing used by :func:`_read_strata`.
    """
    import pandas as pd

    pruefliste = ergebnisse / "pruefliste.csv"
    if not pruefliste.exists():
        raise KodiakError(t("error.workflow.keine_pruefliste", path=pruefliste))
    frame = pd.read_csv(
        pruefliste, dtype=str, keep_default_na=False, encoding="utf-8"
    )
    if "segment_id" not in frame.columns or "stratum" not in frame.columns:
        return []
    items: list[ReviewItem] = []
    for i, record in enumerate(frame.to_dict(orient="records"), start=1):
        raw = str(record["segment_id"]).strip()
        if not raw:
            continue
        try:
            sid = int(raw)
        except ValueError:
            continue
        stratum = str(record["stratum"]).strip()
        if stratum not in ("zufall", "dissens", "gefiltert"):
            raise KonfigurationsFehler(
                t("cli.review.invalid_stratum", i=i, sid=sid, stratum=stratum)
            )
        items.append(ReviewItem(segment_id=sid, stratum=stratum))
    return items


# Accepted ``_relevanz`` cell values (case-insensitive) → stored value.
_RELEVANZ_IMPORT_MAP = {
    "1": "1",
    "ja": "1",
    "yes": "1",
    "0": "0",
    "nein": "0",
    "no": "0",
}


def import_review_csv(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    path: Path,
    codierer: str | None,
    ersetzen: bool,
    codebuch_raw: str,
) -> tuple[int, int]:
    """Import a filled check list as human coder(s); returns ``(written, skipped)``.

    Byte-identical to the M1 ``_import_pruefliste``: the ENTIRE file is validated
    before a single row is written (validate-all-then-write, atomic). Every
    non-empty ``segment_id`` must reference an existing segment and every filled
    value must be an allowed category value; any violation raises
    :class:`KodiakError` (naming the offending row) and nothing is imported.
    Conflicting keys are counted as skipped unless ``ersetzen`` replaces them. The
    created human run rows are always finished (never left ``running``).

    M4 ``_relevanz`` handling: a ``_relevanz`` cell value in
    ``1|0|ja|nein|yes|no`` (case-insensitive) is stored as a human coding under
    the reserved variable :data:`~kodiak.config.RELEVANZ_VARIABLE` (``"1"``/``"0"``,
    ``valid=1``, ``raw_response=""``, covered by ``--ersetzen``). Rules, all
    enforced in the whole-file validation pass:

    * an unrecognized ``_relevanz`` value → ``error.review.relevanz_wert``;
    * ``stratum=='gefiltert'`` rows require a ``_relevanz`` value →
      ``error.review.relevanz_fehlt`` (so a file without the column stays valid
      only when it contains no ``gefiltert`` rows — backward compatibility);
    * a ``_relevanz`` of ``nein`` requires all variable cells to be empty →
      ``error.review.variablen_bei_nein``.
    """
    import pandas as pd

    pv_id, _matched = _resolve_pv(db, codebuch_raw)
    if pv_id is None:
        raise KodiakError(t("cli.review.no_codings"))

    if not path.exists():
        raise KodiakError(t("cli.review.pruefliste_not_found", import_datei=path))

    frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
    if "segment_id" not in frame.columns:
        raise KodiakError(t("cli.review.missing_column"))
    var_names = [v for v in codebuch.variablen_namen() if v in frame.columns]
    allowed = {v: codebuch.variable(v).erlaubte_werte_str() for v in var_names}
    existing_segments = {int(s["id"]) for s in db.iter_segments()}
    has_relevanz_col = RELEVANZ_VARIABLE in frame.columns
    has_stratum_col = "stratum" in frame.columns

    # --- validation pass: build the planned insertions, writing nothing yet. ---
    planned: list[tuple[int, str, str, str]] = []  # (seg_id, coder, variable, value)
    for i, record in enumerate(frame.to_dict(orient="records"), start=1):
        seg_raw = str(record["segment_id"]).strip()
        if not seg_raw:
            continue
        try:
            segment_id = int(seg_raw)
        except ValueError as exc:
            raise KodiakError(
                t("cli.review.invalid_segment_id", i=i, seg_raw=seg_raw)
            ) from exc
        if segment_id not in existing_segments:
            raise KodiakError(
                t("cli.review.segment_missing", i=i, segment_id=segment_id)
            )
        name = codierer or str(record.get("codierer", "")).strip() or "mensch"

        # --- _relevanz cell: normalize, then enforce the stratum/nein rules. ---
        stratum = (
            str(record.get("stratum", "")).strip() if has_stratum_col else ""
        )
        relevanz_raw = (
            str(record.get(RELEVANZ_VARIABLE, "")).strip()
            if has_relevanz_col
            else ""
        )
        relevanz_norm: str | None = None
        if relevanz_raw:
            relevanz_norm = _RELEVANZ_IMPORT_MAP.get(relevanz_raw.casefold())
            if relevanz_norm is None:
                raise KodiakError(
                    t("error.review.relevanz_wert", wert=relevanz_raw)
                )
        if stratum == "gefiltert" and relevanz_norm is None:
            raise KodiakError(t("error.review.relevanz_fehlt", zeile=i))
        if relevanz_norm == "0":
            if any(str(record.get(v, "")).strip() for v in var_names):
                raise KodiakError(t("error.review.variablen_bei_nein", zeile=i))

        for v in var_names:
            value = str(record.get(v, "")).strip()
            if not value:
                continue
            if value not in allowed[v]:
                raise KodiakError(
                    t(
                        "cli.review.value_not_allowed",
                        i=i,
                        value=value,
                        v=v,
                        segment_id=segment_id,
                        allowed=", ".join(allowed[v]),
                    )
                )
            planned.append((segment_id, name, v, value))

        if relevanz_norm is not None:
            planned.append((segment_id, name, RELEVANZ_VARIABLE, relevanz_norm))

    # --- write pass: create coder/run lazily, insert (or replace) per plan. ---
    coder_cache: dict[str, tuple[int, int]] = {}  # name -> (coder_id, run_id)

    def _coder_run(name: str) -> tuple[int, int]:
        if name not in coder_cache:
            coder_id = db.get_or_create_coder(type="human", name=name)
            run_id = db.create_run(coder_id=coder_id, prompt_version_id=pv_id)
            coder_cache[name] = (coder_id, run_id)
        return coder_cache[name]

    n_written = 0
    n_skipped = 0
    try:
        for segment_id, name, v, value in planned:
            coder_id, run_id = _coder_run(name)
            if ersetzen:
                db.delete_coding(
                    segment_id=segment_id,
                    coder_id=coder_id,
                    variable=v,
                    prompt_version_id=pv_id,
                    repeat_index=0,
                )
            inserted = db.insert_coding(
                segment_id=segment_id,
                coder_id=coder_id,
                run_id=run_id,
                prompt_version_id=pv_id,
                variable=v,
                value=value,
                quotes=[],
                rationale=None,
                raw_response="",
                valid=True,
                error=None,
                repeat_index=0,
            )
            if inserted:
                n_written += 1
            else:
                n_skipped += 1
        for _name, (_coder_id, run_id) in coder_cache.items():
            db.finish_run(run_id, status="ok", stats={"n_codings": n_written})
    except Exception:
        # Never leave a human run stuck 'running' on an unexpected write failure.
        for _name, (_coder_id, run_id) in coder_cache.items():
            db.finish_run(run_id, status="error", stats={"n_codings": n_written})
        raise
    return n_written, n_skipped


# --------------------------------------------------------------------------- #
# Blind-coding support (consumed by kodiak/ui/review.py)
# --------------------------------------------------------------------------- #
@dataclass
class ReviewState:
    """A human coder's session over the drawn sample (order + progress)."""

    coder_id: int
    order: list[int]  # randomized segment ids for this coder (stable per name)
    done: set[int]  # segment ids fully coded (all variables) by this coder
    total: int


def start_review(
    db: Database,
    codebuch: Codebuch,
    *,
    coder_name: str,
    items: list[ReviewItem],
    prompt_version_id: int,
    seed: int = REVIEW_SEED,
) -> ReviewState:
    """Begin (or resume) a blind-coding session for ``coder_name``.

    The segment order is shuffled deterministically per coder name, so the same
    coder always sees the same order across pause/resume. ``done`` holds the
    segments this coder has coded on EVERY codebook variable (valid rows).
    Strata are mixed into one order and never surfaced (blindness).
    """
    coder_id = db.get_or_create_coder(type="human", name=coder_name)
    order = [i.segment_id for i in items]
    random.Random(f"{seed}:{coder_name}").shuffle(order)

    var_names = set(codebuch.variablen_namen())
    coded: dict[int, set[str]] = defaultdict(set)
    for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=prompt_version_id):
        if int(c["valid"]) != 1:
            continue
        coded[int(c["segment_id"])].add(c["variable"])
    done = {sid for sid in order if var_names <= coded.get(sid, set())}
    return ReviewState(coder_id=coder_id, order=order, done=done, total=len(order))


def review_run_id(db: Database, *, coder_id: int, prompt_version_id: int) -> int:
    """Return the singleton ``blind-ui`` run for ``(coder, pv)``, creating it once.

    Interactive codings share one container run per coder+pv. An existing run
    tagged ``{"quelle": "blind-ui"}`` is reused; otherwise a run is created and
    immediately finished ``ok`` (never left ``running``, M1 amendment 8).
    """
    rows = db._conn.execute(
        "SELECT id, stats_json FROM runs "
        "WHERE coder_id = ? AND prompt_version_id = ?",
        (coder_id, prompt_version_id),
    ).fetchall()
    for r in rows:
        raw = r["stats_json"]
        try:
            stats = json.loads(raw) if raw else {}
        except (json.JSONDecodeError, ValueError):
            stats = {}
        if isinstance(stats, dict) and stats.get("quelle") == "blind-ui":
            return int(r["id"])
    run_id = db.create_run(coder_id=coder_id, prompt_version_id=prompt_version_id)
    db.finish_run(run_id, status="ok", stats={"quelle": "blind-ui"})
    return run_id


def save_human_value(
    db: Database,
    codebuch: Codebuch,
    *,
    coder_id: int,
    run_id: int,
    prompt_version_id: int,
    segment_id: int,
    variable: str,
    value: str,
) -> None:
    """Store one human category pick, replacing any earlier pick (re-click fix).

    An illegal value raises :class:`KodiakError`. The prior coding for this
    ``(segment, coder, variable, pv)`` is deleted before inserting the new valid
    row, so corrections just work. A segment comment previously stored on the
    row via :func:`save_segment_comment` (which writes ``codings.rationale`` on
    ALL of the coder's rows for the segment) is carried over to the replacement
    row, so a correction never partially erases the comment; a first-time pick
    stays ``rationale=None``.
    """
    var = codebuch.variable(variable)
    if value not in var.erlaubte_werte_str():
        raise KodiakError(
            t("error.workflow.wert_unzulaessig", wert=value, variable=variable)
        )
    # Preserve an existing segment comment across the delete/insert replacement.
    rationale: str | None = None
    for c in db.codings_by_coder(coder_id=coder_id, prompt_version_id=prompt_version_id):
        if int(c["segment_id"]) == segment_id and c["variable"] == variable:
            rationale = c["rationale"]
            break
    db.delete_coding(
        segment_id=segment_id,
        coder_id=coder_id,
        variable=variable,
        prompt_version_id=prompt_version_id,
        repeat_index=0,
    )
    db.insert_coding(
        segment_id=segment_id,
        coder_id=coder_id,
        run_id=run_id,
        prompt_version_id=prompt_version_id,
        variable=variable,
        value=value,
        quotes=[],
        rationale=rationale,
        raw_response="",
        valid=True,
        error=None,
        repeat_index=0,
    )


def save_segment_comment(
    db: Database,
    *,
    coder_id: int,
    prompt_version_id: int,
    segment_id: int,
    comment: str | None,
) -> int:
    """Attach a segment comment to all of this coder's codings for the segment.

    Per plan §8.6 the comment lands on ``codings.rationale`` of the human coder;
    returns the number of rows updated.
    """
    return db.update_rationale(
        segment_id=segment_id,
        coder_id=coder_id,
        prompt_version_id=prompt_version_id,
        rationale=comment,
    )


# --------------------------------------------------------------------------- #
# Pilot mode (plan §8.5)
# --------------------------------------------------------------------------- #
@dataclass
class VerteilungsVergleich:
    """Order-test comparison, per nominal variable × coder (shares under two pvs)."""

    variable: str
    coder_name: str
    kategorien: list[str]  # ACTIVE codebook order
    anteil_original: list[float]  # share of valid codings per category, active pv
    anteil_permutiert: list[float]  # same under the permuted pv
    max_verschiebung: float  # max abs difference (0..1)


@dataclass
class DissensFall:
    """A pilot-sample segment on which the models disagree."""

    segment_id: int
    text: str
    # variable -> coder_name -> (value, begruendung); valid codings only.
    codings: dict[str, dict[str, tuple[str | None, str]]]
    variablen_mit_dissens: list[str]  # >= 2 distinct valid values among LLM coders


@dataclass
class PilotResult:
    """Everything a pilot round produces (diagnostic only; never reportable)."""

    sample_ids: list[int]
    prompt_version_id: int
    stats: dict[str, dict]  # run_coding stats per model
    report: ReliabilityReport  # scope="diagnostic", coder_group="llm", sample only
    confusion: list[ConfusionResult]  # pairwise model × model on the sample
    dissens: list[DissensFall]
    order_test: list[VerteilungsVergleich] | None  # None unless reihenfolge_test ran
    order_test_uebersprungen: str | None  # localized info, or None
    paused: bool


def draw_pilot_sample(
    db: Database,
    *,
    n: int,
    ergebnisse: Path,
    seed: int = REVIEW_SEED,
    only_relevant: bool = False,
) -> list[int]:
    """Return the pilot segment ids, persisting/reusing ``pilotstichprobe.csv``.

    When the CSV exists it is reused verbatim (a repeated pilot after codebook
    edits re-codes the SAME segments — the point of piloting). Otherwise a simple
    random sample of ``min(n, N)`` segment ids is drawn deterministically, written
    (single ``segment_id`` column) and returned. No segments → :class:`KodiakError`.

    ``only_relevant`` (M4): when the relevance filter is active the sample is drawn
    from the relevant (``relevant = 1``) segments only, so a pilot never touches
    discarded segments (which coding would refuse anyway).
    """
    csv_path = ergebnisse / "pilotstichprobe.csv"
    if csv_path.exists():
        ids: list[int] = []
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for record in reader:
                raw = str(record.get("segment_id", "")).strip()
                if not raw:
                    continue
                try:
                    ids.append(int(raw))
                except ValueError:
                    continue
        return ids

    if only_relevant:
        seg_ids = [
            int(s["id"]) for s in db.iter_segments_with_document(relevanz="relevant")
        ]
    else:
        seg_ids = [int(s["id"]) for s in db.iter_segments()]
    if not seg_ids:
        raise KodiakError(t("error.workflow.stichprobe_leer"))
    sample = random.Random(seed).sample(seg_ids, min(n, len(seg_ids)))

    ergebnisse.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["segment_id"])
        for sid in sample:
            writer.writerow([sid])
    return sample


def run_pilot(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    codebuch_raw: str,
    env: Mapping[str, str],
    ergebnisse: Path,
    n: int = 30,
    reihenfolge_test: bool = False,
    force_mock: bool = False,
    progress: Callable[[CodingProgress], None] | None = None,
) -> PilotResult:
    """Run a pilot round on a small random sample (diagnostic; never reportable).

    Codes the sample with every active model under the active prompt version,
    computes a diagnostic LLM-only reliability report and pairwise model×model
    confusion (labelled consistency, never validity), collects the dissent cases,
    and — when ``reihenfolge_test`` — codes the sample again with a permuted
    category order under its own prompt version to diagnose position bias. Pilot
    codings under the active pv count toward the full run (resume) by design.
    """
    if not config.aktive_modelle():
        raise KonfigurationsFehler(t("error.config.no_active_models"))

    # M4: with the filter active, refuse while segments are undecided and sample
    # from the relevant (coded) population only (same guard as coding).
    filter_aktiv = bool(config.relevanzfilter and config.relevanzfilter.aktiv)
    if filter_aktiv:
        counts = db.count_segments_by_relevance()
        if counts["offen"] > 0:
            raise KodiakError(
                t("error.coding.filter_ausstehend", n=counts["offen"])
            )

    pv = ensure_prompt_version(db, codebuch_raw)
    ids = draw_pilot_sample(
        db, n=n, ergebnisse=ergebnisse, seed=REVIEW_SEED, only_relevant=filter_aktiv
    )
    id_set = set(ids)

    stats = run_coding(
        db,
        config,
        codebuch,
        prompt_version_id=pv,
        env=env,
        progress=progress,
        force_mock=force_mock,
        segment_ids=id_set,
    )
    paused = any(
        s.get("n_provider_fehler", 0) > 0 or s.get("fehler") for s in stats.values()
    )

    report = reliability_report(
        db,
        codebuch,
        prompt_version_id=pv,
        segment_ids=id_set,
        coder_types=["llm"],
        scope="diagnostic",
    )

    # LLM coders that actually produced >= 1 valid coding on the sample under pv.
    llm_all = {int(r["id"]) for r in db.list_coders(type="llm")}
    coder_name: dict[int, str] = {}
    llm_with_coding: set[int] = set()
    # valid-value tallies for dissent detection: sid -> var -> {coder_name: (value, beg)}
    seg_var_coder: dict[int, dict[str, dict[str, tuple[str | None, str]]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    seg_var_values: dict[int, dict[str, set[str | None]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for c in db.iter_codings(prompt_version_id=pv, valid=True):
        if int(c["repeat_index"]) != 0:
            continue
        sid = int(c["segment_id"])
        if sid not in id_set:
            continue
        cid = int(c["coder_id"])
        if cid not in llm_all:
            continue
        llm_with_coding.add(cid)
        name = coder_name.get(cid)
        if name is None:
            name = db.get_coder(cid)["name"]
            coder_name[cid] = name
        var = c["variable"]
        value = c["value"]
        begruendung = c["rationale"] or ""
        seg_var_coder[sid][var][name] = (value, begruendung)
        seg_var_values[sid][var].add(value)
    llm_ids = sorted(llm_with_coding)

    # Pairwise model × model confusion on the sample (consistency, not validity).
    confusion: list[ConfusionResult] = []
    for var in codebuch.variablen:
        categories = var.erlaubte_werte_str()
        rows = db.codings_for_reliability(
            prompt_version_id=pv,
            variable=var.name,
            coder_types=None,
            segment_ids=id_set,
        )
        for a, b in _unordered_pairs(llm_ids):
            result = confusion_matrix(
                rows,
                variable=var.name,
                ref_coder_ids=[a],
                pred_coder_id=b,
                categories=categories,
                ref_label=coder_name[a],
                pred_coder_name=coder_name[b],
                segment_ids=id_set,
            )
            if result is not None:
                confusion.append(result)

    # Dissent cases: any variable with >= 2 distinct valid values among LLM coders.
    var_order = codebuch.variablen_namen()
    dissens: list[DissensFall] = []
    for sid in sorted(id_set):
        mit_dissens = [
            v for v in var_order if len(seg_var_values[sid].get(v, set())) >= 2
        ]
        if not mit_dissens:
            continue
        codings = {
            v: dict(seg_var_coder[sid][v])
            for v in var_order
            if v in seg_var_coder[sid]
        }
        dissens.append(
            DissensFall(
                segment_id=sid,
                text=db.get_segment(sid)["text"],
                codings=codings,
                variablen_mit_dissens=mit_dissens,
            )
        )

    # Optional category-order test (nominal variables only, own prompt version).
    order_test: list[VerteilungsVergleich] | None = None
    order_test_uebersprungen: str | None = None
    if reihenfolge_test:
        nominal_vars = [
            v
            for v in codebuch.variablen
            if v.typ == "nominal" and len(v.kategorien) >= 2
        ]
        if not nominal_vars:
            order_test_uebersprungen = t("workflow.pilot.order_skipped")
        else:
            permutiert = permute_codebuch(codebuch, seed=REVIEW_SEED)
            yaml2 = dump_codebuch_yaml(permutiert)
            template = render_template_text()
            pv2 = db.get_or_create_prompt_version(
                hash=prompt_version_hash(template, yaml2),
                template_text=template,
                codebook_yaml=yaml2,
            )
            run_coding(
                db,
                config,
                permutiert,
                prompt_version_id=pv2,
                env=env,
                progress=progress,
                force_mock=force_mock,
                segment_ids=id_set,
            )
            order_test = _order_test_rows(db, nominal_vars, pv, pv2, id_set)

    return PilotResult(
        sample_ids=ids,
        prompt_version_id=pv,
        stats=stats,
        report=report,
        confusion=confusion,
        dissens=dissens,
        order_test=order_test,
        order_test_uebersprungen=order_test_uebersprungen,
        paused=paused,
    )


def _unordered_pairs(ids: list[int]) -> list[tuple[int, int]]:
    """Every unordered pair ``(a, b)`` with ``a < b`` from ``ids`` (sorted input)."""
    pairs: list[tuple[int, int]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            pairs.append((ids[i], ids[j]))
    return pairs


def _order_test_rows(
    db: Database,
    nominal_vars: list,
    pv: int,
    pv2: int,
    id_set: set[int],
) -> list[VerteilungsVergleich]:
    """Per nominal variable × coder: category shares under the original vs. pv2."""
    out: list[VerteilungsVergleich] = []
    for var in nominal_vars:
        cats = var.erlaubte_werte_str()

        def _counts(pv_id: int) -> dict[int, tuple[str, dict[str, int]]]:
            acc: dict[int, tuple[str, dict[str, int]]] = {}
            for r in db.codings_for_reliability(
                prompt_version_id=pv_id,
                variable=var.name,
                coder_types=["llm"],
                segment_ids=id_set,
            ):
                cid = int(r["coder_id"])
                name, counts = acc.setdefault(cid, (r["coder_name"], {}))
                counts[r["value"]] = counts.get(r["value"], 0) + 1
            return acc

        counts_o = _counts(pv)
        counts_p = _counts(pv2)
        for cid in sorted(set(counts_o) | set(counts_p)):
            name = (counts_o.get(cid) or counts_p.get(cid))[0]
            co = counts_o.get(cid, (name, {}))[1]
            cp = counts_p.get(cid, (name, {}))[1]
            total_o = sum(co.values())
            total_p = sum(cp.values())
            anteil_o = [co.get(c, 0) / total_o if total_o else 0.0 for c in cats]
            anteil_p = [cp.get(c, 0) / total_p if total_p else 0.0 for c in cats]
            max_shift = max(
                (abs(a - b) for a, b in zip(anteil_o, anteil_p)), default=0.0
            )
            out.append(
                VerteilungsVergleich(
                    variable=var.name,
                    coder_name=name,
                    kategorien=cats,
                    anteil_original=anteil_o,
                    anteil_permutiert=anteil_p,
                    max_verschiebung=max_shift,
                )
            )
    return out
