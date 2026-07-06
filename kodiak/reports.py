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
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import Environment, FileSystemLoader

from kodiak.i18n import get_language, t

if TYPE_CHECKING:  # type-only imports; no runtime import cycle
    from kodiak.config import Codebuch, Config
    from kodiak.db import Database
    from kodiak.reliability import ConfusionResult, ReliabilityReport


_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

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
def _env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=True,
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

        # Colour attribute on the segment span (valid codings only).
        if valid:
            entry = cat_index.get(variable, {}).get(str(value)) if value is not None else None
            if entry is not None:
                seg_by_id[int(r["segment_id"])]["attrs"].append(
                    (cid, variable, entry["bg"])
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
    variable_options = [{"name": v.name, "label": v.name} for v in codebuch.variablen]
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
    out_path: Path,
) -> Path:
    """Render the static reliability report to ``out_path``; return the path."""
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
        blocks=_block_views(blocks),
        confusion=_confusion_views(codebuch, confusion),
        coder_stats=stats_view,
    )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path
