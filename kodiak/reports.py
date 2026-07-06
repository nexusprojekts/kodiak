"""Jinja2 HTML reports: switchable document view + static reliability report.

Both renderers emit fully self-contained HTML (inline CSS, inline vanilla JS, no
external URLs/fonts/CDNs) so a report can be opened, mailed, or archived offline.
Jinja2 autoescape is on because segment texts are untrusted (XSS). The report
language is whatever ``kodiak.i18n`` is currently set to: the CLI/UI apply
``config.sprache`` before calling in, and reports never touch ``set_language``
themselves (see docs/dev/M3_CONTRACT.md §6). All identifiers/docstrings English.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import Environment, FileSystemLoader

from kodiak.i18n import get_language, t

if TYPE_CHECKING:  # type-only imports; no runtime import cycle
    from kodiak.config import Codebuch, Config
    from kodiak.db import Database
    from kodiak.reliability import ConfusionResult, ReliabilityReport


_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

# Default category palette (§6.1); cycled by category index when a category has
# no explicit ``farbe``. Segment backgrounds use the colour at 40% alpha ("66").
_PALETTE = [
    "#4E79A7",
    "#F28E2B",
    "#E15759",
    "#76B7B2",
    "#59A14F",
    "#EDC948",
    "#B07AA1",
    "#FF9DA7",
    "#9C755F",
    "#BAB0AC",
]

_HEX7 = re.compile(r"#[0-9A-Fa-f]{6}")


@dataclass
class ReliabilityBlock:
    """One reliability section of the report (title/note already localized)."""

    titel: str
    hinweis: str | None  # localized consistency disclaimer or None
    report: "ReliabilityReport"


# --------------------------------------------------------------------------- #
# Small pure helpers (also injected into the Jinja context for formatting)
# --------------------------------------------------------------------------- #
def slugify(value: str, *, max_len: int = 60) -> str:
    """Slugify ``value`` for a file name (see §6).

    Lowercases, maps every char not in ``[a-z0-9_-]`` to ``-``, collapses runs,
    strips leading/trailing ``-``, truncates to ``max_len`` and falls back to
    ``"dokument"`` for an empty result.
    """
    value = (value or "").lower()
    value = re.sub(r"[^a-z0-9_-]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-")
    value = value[:max_len].strip("-")
    return value or "dokument"


def _bg(color7: str) -> str:
    """Return the 40%-alpha background form of a 7-char hex colour ("66")."""
    return f"{color7}66" if _HEX7.fullmatch(color7 or "") else color7


def _fmt(x: float | None, digits: int) -> str:
    """Format a float to ``digits`` decimals, ``None`` -> the en-dash ``–``."""
    return "–" if x is None else f"{x:.{digits}f}"


def _ci(low: float | None, high: float | None) -> str:
    """Format a confidence interval ``[low, high]`` (3 decimals) or ``–``."""
    if low is None or high is None:
        return "–"
    return f"[{low:.3f}, {high:.3f}]"


def _pct1(share: float | None) -> str:
    """Format a 0..1 share as a one-decimal percentage, ``None`` -> ``–``."""
    return "–" if share is None else f"{share * 100:.1f} %"


def _coder_typ(typ: str) -> str:
    """Localized coder-type label (``report.typ.llm`` / ``report.typ.human``)."""
    return t("report.typ.human") if typ == "human" else t("report.typ.llm")


def _fn_params(fn: Mapping) -> dict[str, str]:
    """Preformat a false-negative estimate dict for ``report.fn_schaetzung``.

    ``fn`` carries the raw floats/ints produced by ``workflow.run_analyze``
    (``fn_quote``, ``ci_low``/``ci_high``, ``n_*`` counts); the quote becomes a
    one-decimal percentage and the CI bounds three-decimal strings (§0), every
    other value a plain string, so the caller passes finished strings into
    ``t(...)``.
    """
    return {
        "quote": f"{float(fn['fn_quote']) * 100:.1f} %",
        "n_relevant": str(fn["n_relevant_laut_mensch"]),
        "n_bewertet": str(fn["n_bewertet"]),
        "ci_low": f"{float(fn['ci_low']):.3f}",
        "ci_high": f"{float(fn['ci_high']):.3f}",
        "n_codierer": str(fn["n_codierer"]),
        "n_stichprobe": str(fn["n_stichprobe"]),
        "n_verworfen": str(fn["n_verworfen"]),
    }


def _stability_table(stab: Mapping | None) -> dict[str, Any] | None:
    """Preformat a ``stabilitaet.json`` payload for the report templates.

    Returns ``None`` when there is nothing to show, else a dict with the meta
    values (``v`` variants, ``p`` paraphrases, ``n`` segments, ``seed``) plus one
    ``rows`` entry per model × variable (alpha formatted to three decimals or the
    en-dash). Shared by the reliability HTML report and the Markdown methods
    report; the section is always labelled *diagnostic* (inter-prompt
    reliability), never validity/reliability evidence (CLAUDE.md "Niemals").
    """
    if not stab:
        return None
    varianten = stab.get("varianten") or []
    rows: list[dict[str, Any]] = []
    for model, per_var in (stab.get("modelle") or {}).items():
        for variable, info in per_var.items():
            rows.append(
                {
                    "modell": model,
                    "variable": variable,
                    "alpha": _fmt(info.get("alpha"), 3),
                    "n": info.get("n_units"),
                    "varianten": info.get("n_varianten"),
                }
            )
    return {
        "v": len(varianten),
        "p": stab.get("n_paraphrasen", 0),
        "n": stab.get("n_segmente"),
        "seed": stab.get("seed"),
        "rows": rows,
    }


def _parse_params(raw: str | None) -> dict[str, Any]:
    """Parse a ``coders.params_json`` column into a dict (empty/None-safe)."""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _compact_params(params: Mapping[str, Any]) -> str:
    """Render selected coder parameters as a compact ``key=value`` string.

    Shows temperature, seed and the Ollama digest/quantization (when present and
    non-null) — the reproducibility-relevant fields (plan §8.4). ``–`` when none
    apply.
    """
    parts: list[str] = []
    for key in ("temperature", "seed", "max_tokens", "ollama_digest",
                "ollama_quantisierung"):
        if params.get(key) is not None:
            parts.append(f"{key}={params[key]}")
    return ", ".join(parts) if parts else "–"


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="minutes")


def _parse_quotes(raw: str | None) -> list[str]:
    """Parse a ``quotes_json`` column into a list of strings (empty/None-safe)."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    return [str(q) for q in data]


# --------------------------------------------------------------------------- #
# Jinja environment
# --------------------------------------------------------------------------- #
def _env(*, autoescape: bool = True) -> Environment:
    return Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=autoescape,
        trim_blocks=True,
        lstrip_blocks=True,
    )


# --------------------------------------------------------------------------- #
# Category colour / label bookkeeping
# --------------------------------------------------------------------------- #
def _category_index(codebuch: "Codebuch") -> dict[str, dict[str, dict[str, str]]]:
    """Map ``variable -> value_str -> {label, color7, bg}`` in codebook order."""
    index: dict[str, dict[str, dict[str, str]]] = {}
    for var in codebuch.variablen:
        lut: dict[str, dict[str, str]] = {}
        for i, kat in enumerate(var.kategorien):
            color7 = kat.farbe or _PALETTE[i % len(_PALETTE)]
            lut[str(kat.wert)] = {
                "label": kat.label,
                "color7": color7,
                "bg": _bg(color7),
            }
        index[var.name] = lut
    return index


def _label_for(index: Mapping, variable: str, value: str | None) -> str:
    """Category label for a stored value; falls back to the raw value / dash."""
    entry = index.get(variable, {}).get(str(value)) if value is not None else None
    if entry is not None:
        return entry["label"]
    return value if value is not None else "—"


# --------------------------------------------------------------------------- #
# Prompt-version hash lookup (no public db getter by id exists in M3)
# --------------------------------------------------------------------------- #
def _pv_hash(db: "Database", prompt_version_id: int) -> str:
    """Return the (full) hash of a prompt version, or ``""`` if unavailable."""
    try:
        row = db._conn.execute(  # noqa: SLF001 — no public getter-by-id in db.py
            "SELECT hash FROM prompt_versions WHERE id = ?", (prompt_version_id,)
        ).fetchone()
    except Exception:
        return ""
    return "" if row is None else str(row["hash"])


# --------------------------------------------------------------------------- #
# Document report
# --------------------------------------------------------------------------- #
def _build_text_parts(
    doc_text: str, segments: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Interleave plain text gaps and segment spans over the document text.

    Segments carry ``char_start``/``char_end``; when the offsets are unusable
    (None, out of range, crossing, or overlapping) the whole document is rendered
    as the segment texts appended in position order instead.
    """
    ordered = sorted(segments, key=lambda s: (s["position"]))
    usable = True
    n = len(doc_text)
    by_start = sorted(segments, key=lambda s: (s["char_start"] if s["char_start"] is not None else -1))
    cursor = 0
    for s in by_start:
        cs, ce = s["char_start"], s["char_end"]
        if cs is None or ce is None or cs < 0 or ce > n or cs > ce or cs < cursor:
            usable = False
            break
        cursor = ce

    parts: list[dict[str, Any]] = []
    if usable:
        cursor = 0
        for s in by_start:
            cs, ce = s["char_start"], s["char_end"]
            if cs > cursor:
                parts.append({"kind": "text", "text": doc_text[cursor:cs]})
            parts.append(
                {
                    "kind": "segment",
                    "position": s["position"],
                    "text": doc_text[cs:ce],
                    "attrs": s["attrs"],
                }
            )
            cursor = ce
        if cursor < n:
            parts.append({"kind": "text", "text": doc_text[cursor:]})
    else:  # fallback: append segment texts in position order, no gaps
        for s in ordered:
            parts.append(
                {
                    "kind": "segment",
                    "position": s["position"],
                    "text": s["segment_text"],
                    "attrs": s["attrs"],
                }
            )
    return parts


def render_document_report(
    db: "Database",
    config: "Config",
    codebuch: "Codebuch",
    *,
    document_id: int,
    prompt_version_id: int,
    out_dir: Path,
) -> Path:
    """Render the switchable per-document HTML report; return the written path."""
    out_dir = Path(out_dir)
    document = db.get_document(document_id)
    rows = db.codings_for_document(
        document_id=document_id, prompt_version_id=prompt_version_id
    )
    cat_index = _category_index(codebuch)
    # Map each variable name to its position in the codebook. The highlight
    # attribute is keyed on this numeric index (always HTML-attribute-safe)
    # rather than the raw variable name, which would break the attribute for any
    # name containing a space or other attribute-name-illegal character.
    var_pos = {v.name: i for i, v in enumerate(codebuch.variablen)}
    doc_text = document["text"] or ""

    # Distinct segments (keyed by segment id) carrying their colour attributes.
    seg_by_id: dict[int, dict[str, Any]] = {}
    for r in rows:
        sid = int(r["segment_id"])
        if sid not in seg_by_id:
            seg_by_id[sid] = {
                "position": int(r["position"]),
                "char_start": r["char_start"],
                "char_end": r["char_end"],
                "segment_text": r["segment_text"] or "",
                "attrs": [],  # list of (coder_id, variable, bg) for valid codings
            }

    # Coders present on this document (for the <select>), and per-segment details.
    coders: dict[int, dict[str, str]] = {}
    details: dict[int, dict[str, Any]] = {}  # position -> {position, codings}
    for r in rows:
        cid = int(r["coder_id"])
        coders.setdefault(
            cid, {"id": cid, "name": r["coder_name"], "type": r["coder_type"]}
        )
        variable = r["variable"]
        value = r["value"]
        valid = int(r["valid"]) == 1

        # Colour attribute on the segment span (valid codings only). Keyed on the
        # variable's codebook index so multi-word variable names stay valid.
        if valid:
            entry = cat_index.get(variable, {}).get(str(value)) if value is not None else None
            pos_idx = var_pos.get(variable)
            if entry is not None and pos_idx is not None:
                seg_by_id[int(r["segment_id"])]["attrs"].append(
                    (cid, pos_idx, entry["bg"])
                )

        pos = int(r["position"])
        bucket = details.setdefault(pos, {"position": pos, "codings": []})
        bucket["codings"].append(
            {
                "coder_name": r["coder_name"],
                "coder_typ": _coder_typ(r["coder_type"]),
                "variable": variable,
                "value_label": _label_for(cat_index, variable, value),
                "valid": valid,
                "error": r["error"],
                "quotes": _parse_quotes(r["quotes_json"]),
                "rationale": r["rationale"],
            }
        )

    coder_list = sorted(coders.values(), key=lambda c: c["name"])
    coder_options = [
        {"id": c["id"], "label": f"{c['name']} ({_coder_typ(c['type'])})"}
        for c in coder_list
    ]
    # The <option> value carries the numeric codebook index (matching the span's
    # data-k-<cid>-<index> attribute); the label still shows the human name.
    variable_options = [
        {"name": i, "label": v.name} for i, v in enumerate(codebuch.variablen)
    ]
    legend = [
        {
            "variable": v.name,
            "categories": [
                {"label": entry["label"], "color7": entry["color7"]}
                for entry in cat_index.get(v.name, {}).values()
            ],
        }
        for v in codebuch.variablen
    ]

    text_parts = _build_text_parts(doc_text, list(seg_by_id.values()))
    details_list = [details[pos] for pos in sorted(details)]

    date = document["date"]
    header = {
        "title": document["title"] or document["source_id"],
        "date_display": date if date else t("report.ohne_datum"),
        "source_id": document["source_id"],
        "project": config.projekt.name,
        "pv_hash8": _pv_hash(db, prompt_version_id)[:8],
        "timestamp": _now_iso(),
    }

    html = _env().get_template("report_dokument.html.j2").render(
        t=t,
        get_language=get_language,
        header=header,
        coders=coder_options,
        variables=variable_options,
        legend=legend,
        text_parts=text_parts,
        details=details_list,
    )

    source_id = document["source_id"]
    path = out_dir / "reports" / f"{document_id:04d}_{slugify(source_id)}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    return path


def render_all_document_reports(
    db: "Database",
    config: "Config",
    codebuch: "Codebuch",
    *,
    prompt_version_id: int,
    out_dir: Path,
) -> list[Path]:
    """Render a report for every document with >= 1 coding under ``pv`` (by id)."""
    paths: list[Path] = []
    for doc in db.iter_documents():
        rows = db.codings_for_document(
            document_id=int(doc["id"]), prompt_version_id=prompt_version_id
        )
        if not rows:
            continue
        paths.append(
            render_document_report(
                db,
                config,
                codebuch,
                document_id=int(doc["id"]),
                prompt_version_id=prompt_version_id,
                out_dir=out_dir,
            )
        )
    return paths


# --------------------------------------------------------------------------- #
# Reliability report
# --------------------------------------------------------------------------- #
def _pairwise_view(report: "ReliabilityReport", variable: str) -> dict[str, Any]:
    """Build a coder x coder matrix of pairwise-alpha strings for one variable."""
    pw = report.pairwise.get(variable, {})
    ids = sorted({cid for pair in pw for cid in pair})
    labels = [report.coder_names.get(cid, str(cid)) for cid in ids]
    matrix: list[list[str]] = []
    for i, a in enumerate(ids):
        row: list[str] = []
        for j, c in enumerate(ids):
            if i == j:
                row.append("—")
                continue
            key = (a, c) if (a, c) in pw else (c, a)
            row.append(_fmt(pw.get(key), 2))
        matrix.append(row)
    return {"labels": labels, "matrix": matrix, "has": bool(ids)}


def _block_views(blocks: list[ReliabilityBlock]) -> list[dict[str, Any]]:
    views: list[dict[str, Any]] = []
    for b in blocks:
        variables = [
            {"alpha": ar, "pairwise": _pairwise_view(b.report, name)}
            for name, ar in b.report.per_variable.items()
        ]
        views.append({"titel": b.titel, "hinweis": b.hinweis, "variables": variables})
    return views


def _confusion_views(
    codebuch: "Codebuch", confusion: list["ConfusionResult"]
) -> list[dict[str, Any]]:
    cat_index = _category_index(codebuch)
    views: list[dict[str, Any]] = []
    for cf in confusion:
        lut = cat_index.get(cf.variable, {})
        cat_labels = [
            (lut.get(str(c), {}).get("label", str(c))) for c in cf.categories
        ]
        per_cat = [
            {
                "label": lut.get(str(m.kategorie), {}).get("label", str(m.kategorie)),
                "precision": _fmt(m.precision, 3),
                "recall": _fmt(m.recall, 3),
                "f1": _fmt(m.f1, 3),
                "support": m.support,
            }
            for m in cf.per_category
        ]
        views.append(
            {
                "pred_coder_name": cf.pred_coder_name,
                "variable": cf.variable,
                "ref_label": cf.ref_label,
                "cat_labels": cat_labels,
                "matrix": cf.matrix,
                "accuracy": _fmt(cf.accuracy, 3),
                "n_pairs": cf.n_pairs,
                "per_category": per_cat,
            }
        )
    return views


def render_reliability_report(
    *,
    config: "Config",
    codebuch: "Codebuch",
    blocks: list[ReliabilityBlock],
    confusion: list["ConfusionResult"],
    coder_stats: list[Mapping],
    n_segments: int,
    prompt_version_hash: str,
    warnings: list[str],
    fn_hint: bool,
    fn_schaetzung: Mapping | None = None,
    prompt_stabilitaet: Mapping | None = None,
    out_path: Path,
) -> Path:
    """Render the static reliability report to ``out_path``; return the path.

    When ``fn_schaetzung`` (the false-negative estimate over the ``gefiltert``
    stratum) is present, a neutral information box (``report.fn_titel`` /
    ``report.fn_schaetzung``) is rendered instead of the red ``report.fn_hinweis``
    hint; the red hint remains only for ``fn_hint and not fn_schaetzung`` (M4
    contract §1.9, AC #12).

    ``prompt_stabilitaet`` (the ``stabilitaet.json`` payload, plan §8.9) adds a
    conditional diagnostic section (inter-prompt reliability); ``None`` omits it.
    """
    stats_view = []
    for row in coder_stats:
        n_valid = int(row["n_valid"] or 0)
        n_invalid = int(row["n_invalid"] or 0)
        total = n_valid + n_invalid
        share = (n_invalid / total) if total else None
        stats_view.append(
            {
                "name": row["name"],
                "typ": _coder_typ(row["type"]),
                "n_valid": n_valid,
                "n_invalid": n_invalid,
                "quote": _pct1(share),
            }
        )

    html = _env().get_template("report_reliabilitaet.html.j2").render(
        t=t,
        get_language=get_language,
        fmt=_fmt,
        ci=_ci,
        project=config.projekt.name,
        timestamp=_now_iso(),
        pv_hash8=(prompt_version_hash or "")[:8],
        n_segments=n_segments,
        warnings=warnings,
        fn_hint=fn_hint,
        fn_schaetzung=_fn_params(fn_schaetzung) if fn_schaetzung else None,
        prompt_stabilitaet=_stability_table(prompt_stabilitaet),
        blocks=_block_views(blocks),
        confusion=_confusion_views(codebuch, confusion),
        coder_stats=stats_view,
    )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path


# --------------------------------------------------------------------------- #
# Methods report (Markdown)
# --------------------------------------------------------------------------- #
# Reliability blocks are listed in this fixed order; the human×LLM block is the
# primary reportable figure (rel_hinweis), hence first. Missing keys are skipped.
_REL_BLOCK_ORDER = ("reportable_human_vs_llm", "reportable_llm", "diagnostic_llm")


def _methods_rel_blocks(summary: Mapping) -> list[dict[str, Any]]:
    """Localized reliability-block views for the methods report.

    Reads the ``reliabilitaet.json`` blocks (``analyze_summary``) and produces one
    view per present block with a localized label, the raw schema-vocabulary
    descriptors (scope/coder_group/segment_set stay German — M4 §0) and a
    per-variable row (alpha 3 decimals, CI, % agreement).
    """
    blocks: list[dict[str, Any]] = []
    for key in _REL_BLOCK_ORDER:
        block = summary.get(key)
        if not block:
            continue
        seg = block.get("segment_set")
        if key == "reportable_human_vs_llm":
            label = t("cli.analyze.title_reportable_human")
            primary = True
        elif key == "diagnostic_llm":
            label = t("cli.analyze.title_diagnostic")
            primary = False
        else:  # reportable_llm — reconstruct the LLM label from the segment set
            llm_label = (
                t("cli.analyze.title_random_sample")
                if seg == "zufallsstichprobe"
                else t("cli.analyze.title_full_corpus")
            )
            label = t("cli.analyze.title_reportable_llm", llm_label=llm_label)
            primary = False
        variables = [
            {
                "name": name,
                "alpha": _fmt(v.get("alpha"), 3),
                "ci": _ci(v.get("ci_low"), v.get("ci_high")),
                "prozent": _fmt(v.get("percent_agreement"), 3),
            }
            for name, v in block.get("variablen", {}).items()
        ]
        blocks.append(
            {
                "label": label,
                "primary": primary,
                "scope": block.get("scope"),
                "coder_group": block.get("coder_group"),
                "segment_set": seg,
                "n_segmente": block.get("n_segmente"),
                "variables": variables,
            }
        )
    return blocks


def _pct(n: int, base: int) -> str:
    """Format ``n / base`` as a one-decimal percentage (0.0 % when base is 0)."""
    return f"{(n / base * 100) if base else 0.0:.1f} %"


def _methods_context(
    db: "Database",
    config: "Config",
    *,
    prompt_version_id: int,
    analyze_summary: Mapping,
    sample_info: Mapping | None,
    fn_schaetzung: Mapping | None,
    zeitreihe_pfad: Path | None,
) -> dict[str, Any]:
    """Assemble the (fully preformatted) Jinja context for the methods report."""
    counts = db.count_segments_by_relevance()
    filter_aktiv = config.relevanzfilter.aktiv
    n_total = db.count_segments()

    # --- data source & corpus -------------------------------------------- #
    imp = config.import_
    importer = imp.importer if imp is not None else "–"
    params = imp.params if imp is not None else {}
    params_str = (
        ", ".join(f"{k}={v}" for k, v in params.items()) if params else None
    )
    von, bis = db.document_created_span()

    # --- relevance filter ------------------------------------------------- #
    filter_ctx: dict[str, Any] | None = None
    if filter_aktiv:
        rf = config.relevanzfilter
        schlagwoerter = (
            ", ".join(rf.schlagwoerter)
            if rf.methode in ("schlagwoerter", "beides") and rf.schlagwoerter
            else None
        )
        filter_ctx = {
            "methode": rf.methode or "–",
            "n_relevant": counts["relevant"],
            "n_irrelevant": counts["irrelevant"],
            "n_gesamt": n_total,
            "quote": _pct(counts["relevant"], n_total),
            "schlagwoerter": schlagwoerter,
            "modell": rf.modell if rf.methode in ("llm", "beides") else None,
        }

    # --- coders (models) + runs ------------------------------------------ #
    runs_by_coder: dict[int, list] = {}
    for r in db.list_runs():  # newest first; reversed below for chronology
        runs_by_coder.setdefault(int(r["coder_id"]), []).append(r)
    coders: list[dict[str, Any]] = []
    ollama_coders: list[dict[str, str]] = []
    for c in db.list_coders(type="llm"):
        p = _parse_params(c["params_json"])
        run_cells = [
            f"{r['started_at'] or '–'} – {r['finished_at'] or '–'} "
            f"({r['status'] or '–'})"
            for r in reversed(runs_by_coder.get(int(c["id"]), []))
        ]
        coders.append(
            {
                "name": c["name"],
                "provider": c["provider"] or "–",
                "model": c["model"] or "–",
                "params": _compact_params(p),
                "runs": "; ".join(run_cells) if run_cells else "–",
            }
        )
        if (c["provider"] or "") == "ollama":
            ollama_coders.append(
                {
                    "name": c["name"],
                    "digest": p.get("ollama_digest") or "–",
                    "quant": p.get("ollama_quantisierung") or "–",
                }
            )

    # --- prompt versions -------------------------------------------------- #
    prompt_versions = [
        {
            "hash12": (pv["hash"] or "")[:12],
            "created_at": pv["created_at"] or "–",
            "n_codings": int(pv["n_codings"] or 0),
            "aktiv": int(pv["id"]) == int(prompt_version_id),
        }
        for pv in db.list_prompt_versions()
    ]

    # --- manual review sample -------------------------------------------- #
    sample_ctx: dict[str, Any] | None = None
    if sample_info is not None:
        n_zufall = int(sample_info.get("n_zufall", 0))
        n_gefiltert = int(sample_info.get("n_gefiltert", 0))
        coded_pop = counts["relevant"] if filter_aktiv else n_total
        sample_ctx = {
            "n_zufall": n_zufall,
            "p_zufall": _pct(n_zufall, coded_pop),
            "prozent": f"{config.pruefung.stichprobe_prozent:.1f}",
            "min_n": config.pruefung.stichprobe_min_n,
            "n_dissens": int(sample_info.get("n_dissens", 0)),
            "n_gefiltert": n_gefiltert,
            "p_gefiltert": (
                _pct(n_gefiltert, counts["irrelevant"]) if n_gefiltert > 0 else None
            ),
        }

    # --- invalid-answer rates -------------------------------------------- #
    coder_stats: list[dict[str, Any]] = []
    for row in db.coding_stats_by_coder(prompt_version_id=prompt_version_id):
        n_valid = int(row["n_valid"] or 0)
        n_invalid = int(row["n_invalid"] or 0)
        total = n_valid + n_invalid
        coder_stats.append(
            {
                "name": row["name"],
                "typ": _coder_typ(row["type"]),
                "n_valid": n_valid,
                "n_invalid": n_invalid,
                "quote": _pct1((n_invalid / total) if total else None),
            }
        )

    # --- data protection: every configured provider ---------------------- #
    provider_liste = (
        "; ".join(
            f"{m.name} ({m.provider}, {m.base_url if m.base_url else 'lokal'})"
            for m in config.modelle
        )
        or "–"
    )

    return {
        "t": t,
        "get_language": get_language,
        "datum": date.today().isoformat(),
        # data source & corpus
        "importer": importer,
        "params": params_str,
        "von": von or "–",
        "bis": bis or "–",
        "n_dokumente": db.count_documents(),
        "n_segmente": n_total,
        "strategie": config.segmentierung.strategie,
        # relevance filter
        "filter_aktiv": filter_aktiv,
        "filter": filter_ctx,
        "fn_schaetzung": _fn_params(fn_schaetzung) if fn_schaetzung else None,
        "fn_hint": filter_aktiv and fn_schaetzung is None,
        # coders / prompts
        "coders": coders,
        "prompt_versions": prompt_versions,
        "ollama_coders": ollama_coders,
        # coding procedure
        "k": config.codierung.wiederholungen,
        # review sample
        "sample": sample_ctx,
        # reliability
        "rel_blocks": _methods_rel_blocks(analyze_summary),
        # prompt stability (diagnostic; plan §8.9) — present only after a run
        "prompt_stabilitaet": _stability_table(
            analyze_summary.get("prompt_stabilitaet")
        ),
        # invalid rates
        "coder_stats": coder_stats,
        # time aggregation
        "zeitreihe_aktiv": zeitreihe_pfad is not None,
        "zeiteinheit": config.auswertung.zeiteinheit,
        "reihen": ", ".join(r.name for r in config.auswertung.externe_reihen) or "–",
        # data protection
        "provider_liste": provider_liste,
    }


def render_methods_report(
    db: "Database",
    config: "Config",
    codebuch: "Codebuch",
    *,
    prompt_version_id: int,
    analyze_summary: Mapping,
    sample_info: Mapping | None,
    fn_schaetzung: Mapping | None,
    zeitreihe_pfad: Path | None,
    out_dir: Path,
) -> Path:
    """Render the extended methods report to ``out_dir/methodenbericht.md``.

    The report documents the whole pipeline (data source, relevance filter incl.
    false-negative estimate, coders/prompt versions, coding procedure, review
    sample, reliability with the mandatory human×LLM framing, invalid rates,
    time aggregation, data protection, reproducibility, limitations) in
    ``config.sprache`` (the caller sets the language; §9 keys via ``t``). Every
    figure is preformatted in Python (§0). Returns the written path.
    """
    context = _methods_context(
        db,
        config,
        prompt_version_id=prompt_version_id,
        analyze_summary=analyze_summary,
        sample_info=sample_info,
        fn_schaetzung=fn_schaetzung,
        zeitreihe_pfad=zeitreihe_pfad,
    )
    # autoescape off: this is Markdown, not HTML — no entity-escaping of text.
    md = _env(autoescape=False).get_template("methodenbericht.md.j2").render(**context)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "methodenbericht.md"
    out_path.write_text(md, encoding="utf-8")
    return out_path
