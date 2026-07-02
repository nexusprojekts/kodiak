"""CLI: init | import | segment | code | review | analyze.

The command-line interface wires together every M1 module into the documented
workflow (see docs/PROJEKTPLAN.md §8 and docs/dev/M1_CONTRACT.md §1.10). It uses
the standard-library :mod:`argparse` only (no typer/click dependency).

Every subcommand except ``init`` takes ``--projekt <name-or-path>`` plus optional
``--config`` / ``--codebuch`` / ``--db`` / ``--ergebnisse`` overrides. ``.env`` is
loaded once at the start of :func:`main` (current working directory upward, then
``<project_dir>/.env``). Any :class:`~kodiak.config.KodiakError` is turned into a
German message on stderr with exit code 1.

All identifiers/docstrings are English; user-facing output is German.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import shutil
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from kodiak.config import (
    Codebuch,
    Config,
    KodiakError,
    ProjectPaths,
    load_codebuch,
    load_config,
    project_paths,
    read_codebuch_raw,
    resolve_project_dir,
)
from kodiak.coding import CodingProgress, run_coding
from kodiak.db import Database
from kodiak.export import export_all
from kodiak.importers import get_importer
from kodiak.prompts import prompt_version_hash, render_template_text
from kodiak.reliability import AlphaResult, ReliabilityReport, reliability_report
from kodiak.segmenter import segment, warne_lange_segmente


# Deterministic seed for the review sampling RNG (reproducible check lists).
_REVIEW_SEED = 12345

# Location of the shipped starter templates copied by ``init``.
_EXAMPLES_DIR = Path(__file__).resolve().parents[1] / "examples"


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


def _document_has_segments(db: Database, document_id: int) -> bool:
    """True if the given document already has at least one segment."""
    row = db._conn.execute(
        "SELECT 1 FROM segments WHERE document_id = ? LIMIT 1", (document_id,)
    ).fetchone()
    return row is not None


def _resolve_pv(db: Database, paths: ProjectPaths) -> tuple[int | None, bool]:
    """Resolve the prompt version to analyze/import against.

    Prefer the prompt version whose hash matches the CURRENTLY active codebook,
    so that a codebook *revert* reports on the codebook the user is actually
    using rather than merely the most recently created version (``MAX(id)``).
    Falls back to :meth:`Database.latest_prompt_version_id` when the active
    codebook has not been coded yet.

    Returns ``(pv_id, matched_active)``: ``matched_active`` is ``True`` when a
    prompt version for the active codebook exists. ``pv_id`` is ``None`` only
    when no prompt version exists at all (nothing coded yet).
    """
    latest = db.latest_prompt_version_id()
    if latest is None:
        return None, False
    active_hash = prompt_version_hash(
        render_template_text(), read_codebuch_raw(paths.codebuch_yaml)
    )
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


# --------------------------------------------------------------------------- #
# init
# --------------------------------------------------------------------------- #
def cmd_init(args: argparse.Namespace) -> int:
    """Create a new project directory tree with starter config + codebook."""
    root = resolve_project_dir(args.name)
    paths = project_paths(root)
    for directory in (paths.eingang, paths.extern, paths.ergebnisse, paths.log):
        directory.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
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

    print(f"Projekt angelegt unter: {root}")
    if copied:
        print("Vorlagen kopiert: " + ", ".join(copied))
    print(
        "Nächste Schritte: config.yaml und codebuch.yaml anpassen, Daten nach "
        f"{paths.eingang} legen, dann 'import' ausführen."
    )
    return 0


# --------------------------------------------------------------------------- #
# import
# --------------------------------------------------------------------------- #
def cmd_import(args: argparse.Namespace) -> int:
    """Import documents from the configured importer into the project database."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    importer = get_importer(config.import_.importer)

    db = _open_db(paths)
    try:
        n_new = 0
        n_total = 0
        for doc in importer.load(config.import_.params, project_dir=paths.root):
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
    finally:
        db.close()

    n_skip = n_total - n_new
    print(f"{n_new} neu / {n_skip} übersprungen (dedup).")
    return 0


# --------------------------------------------------------------------------- #
# segment
# --------------------------------------------------------------------------- #
def cmd_segment(args: argparse.Namespace) -> int:
    """Segment every not-yet-segmented document per the configured strategy."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    seg_cfg = config.segmentierung

    db = _open_db(paths)
    try:
        n_segments = 0
        n_docs = 0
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
            lang = warne_lange_segmente(segs)
            if lang:
                print(
                    f"Warnung: Dokument {doc['source_id']} hat sehr lange "
                    f"Segmente (Position {', '.join(str(p) for p in lang)}); "
                    "eventuell kleinere Einheit wählen.",
                    file=sys.stderr,
                )
            db.insert_segments(document_id, segs)
            n_segments += len(segs)
            n_docs += 1
    finally:
        db.close()

    print(f"{n_segments} Segmente aus {n_docs} Dokument(en) erstellt.")
    return 0


# --------------------------------------------------------------------------- #
# code
# --------------------------------------------------------------------------- #
def _make_progress_callback():
    """Return a stdout progress callback rendering a single updating line."""

    def _progress(p: CodingProgress) -> None:
        sys.stdout.write(
            f"\rModell {p.modell}: {p.done}/{p.total} "
            f"(ok {p.ok}, invalid {p.invalid})"
        )
        sys.stdout.flush()

    return _progress


def cmd_code(args: argparse.Namespace) -> int:
    """Code all segments with every active model (``--mock`` forces the mock)."""
    import os

    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    codebuch = load_codebuch(paths.codebuch_yaml)

    template = render_template_text()
    codebook_yaml = read_codebuch_raw(paths.codebuch_yaml)
    pv_hash = prompt_version_hash(template, codebook_yaml)

    db = _open_db(paths)
    try:
        pv_id = db.get_or_create_prompt_version(
            hash=pv_hash, template_text=template, codebook_yaml=codebook_yaml
        )
        stats = run_coding(
            db,
            config,
            codebuch,
            prompt_version_id=pv_id,
            env=os.environ,
            progress=_make_progress_callback(),
            force_mock=args.mock,
        )
    finally:
        db.close()

    print()  # terminate the progress line
    paused = False
    for name, s in stats.items():
        print(
            f"Modell {name}: {s['n_ok']} gültig, {s['n_invalid']} ungültig, "
            f"{s['n_calls']} Aufrufe, {s['tokens']} Tokens, "
            f"{s['kosten_eur']:.4f} EUR."
        )
        if s.get("n_provider_fehler", 0) > 0 or s.get("fehler"):
            paused = True
            fehler = s.get("fehler", "Verbindung zum Anbieter fehlgeschlagen.")
            print(
                f"Modell {name}: Lauf pausiert nach "
                f"{s.get('n_provider_fehler', 0)} fehlgeschlagenen Aufrufen. "
                f"{fehler}\n"
                f"  Nach Behebung 'code' erneut ausführen — bereits codierte "
                f"Segmente werden übersprungen.",
                file=sys.stderr,
            )
    return 1 if paused else 0


# --------------------------------------------------------------------------- #
# review
# --------------------------------------------------------------------------- #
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
    segments: list, pct: float, rng: random.Random
) -> list:
    """Draw a stratified random sample (by month of ``date``, else simple).

    Uses **largest-remainder (Hare) apportionment**: the total sample size
    ``k_total = round(N * pct / 100)`` is computed once over the whole corpus,
    then distributed across the monthly strata as ``floor(quota)`` plus the
    remaining seats handed to the strata with the largest fractional remainder
    (deterministic tie-break by stratum key order). This keeps the overall
    sample size at ``k_total`` regardless of how the dates partition the corpus
    — per-stratum ``round`` would collapse many small monthly strata to 0 and
    shrink the reportable sample several-fold. A date-less corpus is a single
    stratum, so this behaves exactly like a simple random draw of ``k_total``.
    """
    if pct <= 0 or not segments:
        return []
    total_n = len(segments)
    k_total = max(0, min(total_n, round(total_n * pct / 100.0)))
    # Guarantee at least one drawn unit when a positive quota was requested.
    if k_total == 0:
        k_total = 1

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
    alloc = {key: int(math.floor(quotas[key])) for key in keys}
    remaining = k_total - sum(alloc.values())
    # Hand out the leftover seats by largest fractional remainder; ties resolved
    # by stratum key order so the draw is fully deterministic under the seed.
    by_remainder = sorted(keys, key=lambda key: (-(quotas[key] - alloc[key]), key))
    for key in by_remainder[:remaining]:
        alloc[key] += 1

    selected: list = []
    for key in keys:
        k = alloc[key]
        if k > 0:
            grp = sorted(groups[key], key=lambda s: int(s["id"]))
            selected.extend(rng.sample(grp, k))
    return selected


def _write_pruefliste(
    paths: ProjectPaths, codebuch: Codebuch, config: Config, db: Database
) -> Path:
    """Write ``ergebnisse/pruefliste.csv`` (stratified random + dissent rows)."""
    import pandas as pd

    var_names = codebuch.variablen_namen()
    segments = list(db.iter_segments_with_document())
    rng = random.Random(_REVIEW_SEED)

    sampled = _stratified_sample(segments, config.pruefung.stichprobe_prozent, rng)
    sampled_ids = {int(s["id"]) for s in sampled}

    dissent_ids: set[int] = set()
    if config.pruefung.dissens_faelle_einschliessen:
        pv_id = db.latest_prompt_version_id()
        if pv_id is not None:
            dissent_ids = _dissent_segments(db, pv_id) - sampled_ids

    seg_by_id = {int(s["id"]): s for s in segments}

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
        row["codierer"] = ""
        return row

    rows: list[dict] = []
    for sid in sorted(sampled_ids):
        rows.append(_row(seg_by_id[sid], "zufall"))
    for sid in sorted(dissent_ids):
        rows.append(_row(seg_by_id[sid], "dissens"))

    columns = (
        ["segment_id", "document_id", "source_id", "datum", "text", "stratum"]
        + var_names
        + ["codierer"]
    )
    paths.ergebnisse.mkdir(parents=True, exist_ok=True)
    out_path = paths.ergebnisse / "pruefliste.csv"
    pd.DataFrame(rows, columns=columns).to_csv(
        out_path, index=False, encoding="utf-8", sep=","
    )
    return out_path


def _import_pruefliste(
    paths: ProjectPaths,
    codebuch: Codebuch,
    db: Database,
    import_datei: Path,
    codierer_override: str | None,
    *,
    ersetzen: bool = False,
) -> tuple[int, int]:
    """Import a filled check list as human coder(s); returns ``(written, skipped)``.

    The ENTIRE file is validated before a single row is written: every non-empty
    ``segment_id`` must reference an existing segment and every filled value must
    be an allowed category value. Any violation raises :class:`KodiakError`
    (German, naming the offending row) and nothing is imported — so a corrupt row
    can no longer leave a partially written, half-committed human run behind.

    Conflicting keys (a human coding already present for the same resume key) are
    counted as *skipped* and left untouched unless ``ersetzen`` is set, in which
    case the stale coding is deleted first and replaced (the correction path).
    The created human run rows are always finished (``ok``, or ``error`` in the
    except branch) and never left ``running``.
    """
    import pandas as pd

    pv_id, _matched = _resolve_pv(db, paths)
    if pv_id is None:
        raise KodiakError(
            "Es liegen noch keine Codierungen vor. Bitte zuerst 'code' ausführen, "
            "bevor eine Prüfliste importiert wird."
        )

    if not import_datei.exists():
        raise KodiakError(f"Prüfliste nicht gefunden: {import_datei}.")

    frame = pd.read_csv(
        import_datei, dtype=str, keep_default_na=False, encoding="utf-8"
    )
    if "segment_id" not in frame.columns:
        raise KodiakError(
            "Prüfliste ungültig: Spalte 'segment_id' fehlt."
        )
    var_names = [v for v in codebuch.variablen_namen() if v in frame.columns]
    allowed = {v: codebuch.variable(v).erlaubte_werte_str() for v in var_names}
    existing_segments = {int(s["id"]) for s in db.iter_segments()}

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
                f"Prüfliste (Zeile {i}): ungültige segment_id '{seg_raw}'. "
                f"Es wurde nichts importiert."
            ) from exc
        if segment_id not in existing_segments:
            raise KodiakError(
                f"Prüfliste (Zeile {i}): Segment {segment_id} existiert nicht in "
                f"der Projektdatenbank. Es wurde nichts importiert."
            )
        name = (
            codierer_override
            or str(record.get("codierer", "")).strip()
            or "mensch"
        )
        for v in var_names:
            value = str(record.get(v, "")).strip()
            if not value:
                continue
            if value not in allowed[v]:
                raise KodiakError(
                    f"Prüfliste (Zeile {i}): Wert '{value}' für Variable '{v}' "
                    f"(Segment {segment_id}) ist nicht erlaubt. Erlaubt: "
                    f"{', '.join(allowed[v])}. Es wurde nichts importiert."
                )
            planned.append((segment_id, name, v, value))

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


def cmd_review(args: argparse.Namespace) -> int:
    """Write or import the manual check list (blind coding sample)."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    codebuch = load_codebuch(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        if args.import_datei:
            n_written, n_skipped = _import_pruefliste(
                paths,
                codebuch,
                db,
                Path(args.import_datei),
                args.codierer,
                ersetzen=getattr(args, "ersetzen", False),
            )
            if n_skipped:
                print(
                    f"{n_written} manuelle Codierung(en) importiert, {n_skipped} "
                    f"übersprungen (bereits vorhanden — mit --ersetzen "
                    f"überschreiben)."
                )
            else:
                print(f"{n_written} manuelle Codierung(en) importiert.")
        else:
            out_path = _write_pruefliste(paths, codebuch, config, db)
            print(f"Prüfliste geschrieben: {out_path}")
    finally:
        db.close()
    return 0


# --------------------------------------------------------------------------- #
# analyze
# --------------------------------------------------------------------------- #
def _read_strata(paths: ProjectPaths) -> tuple[set[int], set[int]]:
    """Return ``(zufall_ids, dissens_ids)`` read from ``pruefliste.csv`` if any."""
    import pandas as pd

    pruefliste = paths.ergebnisse / "pruefliste.csv"
    if not pruefliste.exists():
        return set(), set()
    frame = pd.read_csv(
        pruefliste, dtype=str, keep_default_na=False, encoding="utf-8"
    )
    if "segment_id" not in frame.columns or "stratum" not in frame.columns:
        return set(), set()
    zufall: set[int] = set()
    dissens: set[int] = set()
    for i, record in enumerate(frame.to_dict(orient="records"), start=1):
        raw = str(record["segment_id"]).strip()
        if not raw:
            continue
        try:
            sid = int(raw)
        except ValueError:
            continue
        # Strict: only exact 'zufall'/'dissens' — anything else (incl. an empty
        # cell) would otherwise silently fall into the reportable set and mix a
        # non-random unit into a figure reported as representative (plan §8.7).
        stratum = str(record["stratum"]).strip()
        if stratum == "zufall":
            zufall.add(sid)
        elif stratum == "dissens":
            dissens.add(sid)
        else:
            raise KodiakError(
                f"Prüfliste (Zeile {i}, Segment {sid}): ungültiger Stratum-Wert "
                f"'{stratum}'. Erlaubt sind nur 'zufall' und 'dissens'."
            )
    return zufall, dissens


def _report_to_dict(
    report: ReliabilityReport, *, segment_set: str, n_segmente: int
) -> dict:
    """Serialize a :class:`ReliabilityReport` into a plain JSON-safe dict.

    ``segment_set`` (``'zufallsstichprobe'`` | ``'gesamter_korpus'`` |
    ``'zufall_und_dissens'``) records which segment set the block was actually
    computed over, and ``n_segmente`` its size, so the JSON can never be read as
    a random-sample figure when it was in fact a full-corpus computation.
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


def _print_report(title: str, report: ReliabilityReport) -> None:
    """Print a compact German summary of one reliability report."""
    print(f"\n{title} (Codierer: {report.coder_group}):")
    for name, r in report.per_variable.items():
        if r.alpha is None:
            alpha_txt = "n/v (zu wenige übereinstimmende Codierungen)"
        else:
            ci = ""
            if r.ci_low is not None and r.ci_high is not None:
                ci = f" [95%-KI {r.ci_low:.3f}–{r.ci_high:.3f}]"
            alpha_txt = f"{r.alpha:.3f}{ci}"
        print(
            f"  {name} ({r.messniveau}): alpha = {alpha_txt}; "
            f"n={r.n_units} Einheiten, {r.n_coders} Codierer."
        )


def cmd_analyze(args: argparse.Namespace) -> int:
    """Compute reliability (reportable/diagnostic), export datasets, write JSON."""
    paths = _resolve_paths(args)
    config = load_config(paths.config_yaml)
    codebuch = load_codebuch(paths.codebuch_yaml)

    db = _open_db(paths)
    try:
        # F14: analyze the pv of the ACTIVE codebook (survives a codebook revert),
        # falling back to the latest pv with a warning when it was never coded.
        pv_id, matched_active = _resolve_pv(db, paths)
        if pv_id is None:
            raise KodiakError(
                "Noch keine Codierungen vorhanden. Bitte zuerst 'code' ausführen."
            )
        if not matched_active:
            print(
                "Warnung: Für die aktuelle Codebuch-Version liegen noch keine "
                "Codierungen vor; ausgewertet wird die zuletzt codierte Version. "
                "Bei Bedarf zuerst 'code' mit dem aktuellen Codebuch ausführen.",
                file=sys.stderr,
            )

        zufall_ids, dissens_ids = _read_strata(paths)
        reportable_ids = zufall_ids or None
        diagnostic_ids = (zufall_ids | dissens_ids) or None

        summary: dict[str, Any] = {"prompt_version_id": pv_id}

        # --- LLM-only: the random sample if one exists, else the whole corpus. ---
        if zufall_ids:
            llm_label = "Zufallsstichprobe"
            llm_segment_set = "zufallsstichprobe"
        else:
            llm_label = "gesamter Korpus (Vollcodierung)"
            llm_segment_set = "gesamter_korpus"
        reportable = reliability_report(
            db,
            codebuch,
            prompt_version_id=pv_id,
            segment_ids=reportable_ids,
            coder_types=["llm"],
            scope="reportable",
        )
        _print_report(f"Berichtbar ({llm_label}, nur LLM)", reportable)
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
        _print_report("Diagnostisch (inkl. Dissens-Fälle, nur LLM)", diagnostic)
        summary["diagnostic_llm"] = _report_to_dict(
            diagnostic,
            segment_set=(
                "zufall_und_dissens"
                if diagnostic_ids is not None
                else "gesamter_korpus"
            ),
            n_segmente=_n_segmente(diagnostic_ids, db),
        )

        # --- Human-vs-LLM: STRICTLY the random sample, never the full corpus. ---
        if db.list_coders(type="human"):
            if not _human_codings_exist(db, pv_id):
                # F9: human coders exist only under an older prompt version.
                print(
                    "Warnung: Manuelle Codierungen liegen nur für eine frühere "
                    "Codebuch-Version vor. Bitte die Prüfliste unter der aktuellen "
                    "Codebuch-Version erneut importieren; die Mensch-LLM-"
                    "Reliabilität wird übersprungen.",
                    file=sys.stderr,
                )
            elif not zufall_ids:
                # F2: without a random sample a reportable human-vs-LLM figure
                # would be computed over the whole corpus (mixing in dissent-only
                # rows) — never present that as reportable (CLAUDE.md, plan §8.7).
                print(
                    "Warnung: Keine Zufallsstichproben-Codierungen vorhanden — "
                    "die Mensch-LLM-Reliabilität wird nicht als berichtbar "
                    "ausgewiesen.",
                    file=sys.stderr,
                )
            else:
                human = reliability_report(
                    db,
                    codebuch,
                    prompt_version_id=pv_id,
                    segment_ids=zufall_ids,
                    coder_types=["llm", "human"],
                    scope="reportable",
                )
                _print_report("Berichtbar (Mensch vs. LLM)", human)
                summary["reportable_human_vs_llm"] = _report_to_dict(
                    human,
                    segment_set="zufallsstichprobe",
                    n_segmente=len(zufall_ids),
                )

        exported = export_all(
            db, config, codebuch, prompt_version_id=pv_id, out_dir=paths.ergebnisse
        )

        paths.ergebnisse.mkdir(parents=True, exist_ok=True)
        json_path = paths.ergebnisse / "reliabilitaet.json"
        json_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    finally:
        db.close()

    print("\nExporte geschrieben:")
    for p in exported:
        print(f"  {p}")
    print(f"  {json_path}")
    return 0


# --------------------------------------------------------------------------- #
# Parser + entry point
# --------------------------------------------------------------------------- #
def _add_project_options(parser: argparse.ArgumentParser) -> None:
    """Add the shared ``--projekt`` plus path-override options to a subparser."""
    parser.add_argument(
        "--projekt",
        required=True,
        help="Projektname (unter ./projekte/<name>) oder Pfad zum Projektordner.",
    )
    parser.add_argument("--config", help="Abweichender Pfad zur config.yaml.")
    parser.add_argument("--codebuch", help="Abweichender Pfad zur codebuch.yaml.")
    parser.add_argument("--db", help="Abweichender Pfad zur Projektdatenbank.")
    parser.add_argument(
        "--ergebnisse", help="Abweichender Ausgabeordner für Ergebnisse."
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser with all subcommands."""
    parser = argparse.ArgumentParser(
        prog="kodiak",
        description=(
            "kodiak – lokale LLM-gestützte qualitative Massenanalyse (M1-CLI)."
        ),
    )
    sub = parser.add_subparsers(dest="command", metavar="befehl")

    p_init = sub.add_parser(
        "init", help="Neues Projektverzeichnis mit Vorlagen anlegen."
    )
    p_init.add_argument(
        "name", help="Projektname (unter ./projekte/<name>) oder Zielpfad."
    )
    p_init.set_defaults(func=cmd_init)

    p_import = sub.add_parser("import", help="Dokumente gemäß Config importieren.")
    _add_project_options(p_import)
    p_import.set_defaults(func=cmd_import)

    p_segment = sub.add_parser("segment", help="Dokumente in Segmente aufteilen.")
    _add_project_options(p_segment)
    p_segment.set_defaults(func=cmd_segment)

    p_code = sub.add_parser("code", help="Segmente durch die Modelle codieren.")
    _add_project_options(p_code)
    p_code.add_argument(
        "--mock",
        action="store_true",
        help="Alle Modelle durch den deterministischen Mock ersetzen (offline).",
    )
    p_code.set_defaults(func=cmd_code)

    p_review = sub.add_parser(
        "review", help="Prüfliste erzeugen oder ausgefüllt importieren."
    )
    _add_project_options(p_review)
    p_review.add_argument(
        "--import-datei",
        dest="import_datei",
        help="Ausgefüllte Prüfliste (CSV) als menschliche Codierung importieren.",
    )
    p_review.add_argument(
        "--codierer",
        help="Name des menschlichen Codierers (überschreibt die CSV-Spalte).",
    )
    p_review.add_argument(
        "--ersetzen",
        action="store_true",
        help="Beim Import vorhandene manuelle Codierungen mit den Werten aus der "
        "Prüfliste überschreiben (statt sie zu überspringen).",
    )
    p_review.set_defaults(func=cmd_review)

    p_analyze = sub.add_parser(
        "analyze", help="Reliabilität berechnen und Datensätze exportieren."
    )
    _add_project_options(p_analyze)
    p_analyze.set_defaults(func=cmd_analyze)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: parse args, load ``.env``, dispatch, map errors to exit 1."""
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
