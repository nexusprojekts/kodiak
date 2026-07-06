"""Intercoder reliability: Krippendorff's alpha, percent agreement, bootstrap CI.

This module computes reliability metrics over the codings produced by the LLM
coders (and optional human counter-samples). Its matrix helpers deliberately
accept plain sequences of coding mappings (``dict`` or ``sqlite3.Row``) so they
can be unit-tested without a database.

Key facts about the ``krippendorff`` package (see docs/dev/M1_CONTRACT.md §1.8
and §5): ``reliability_data`` must be a NUMERIC array shaped ``(coders x units)``
with missing cells encoded as ``np.nan``. Nominal string categories are
therefore mapped to integer indices in codebook order before the call. Any
undefined case (fewer than two coders, no overlapping units) yields ``None``
rather than crashing.

The reportable-vs-diagnostic and human-vs-LLM separations are enforced by the
caller (``cli.analyze``) via the ``segment_ids`` and ``coder_types`` arguments;
a diagnostic (dissent-inclusive) alpha must never be labelled reportable
(CLAUDE.md "Niemals"). All identifiers/docstrings are English.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import TYPE_CHECKING

import krippendorff
import numpy as np

if TYPE_CHECKING:  # type-only imports; no runtime dependency for unit tests
    from kodiak.config import Codebuch
    from kodiak.db import Database


# --------------------------------------------------------------------------- #
# Result dataclasses
# --------------------------------------------------------------------------- #
@dataclass
class AlphaResult:
    """Reliability figures for a single variable over one coder group/scope."""

    variable: str
    messniveau: str  # "nominal" | "ordinal"
    alpha: float | None  # None when undefined (<2 coders / no overlap)
    n_units: int
    n_coders: int
    percent_agreement: float | None
    ci_low: float | None
    ci_high: float | None


@dataclass
class ReliabilityReport:
    """Bundle of per-variable results plus metadata about the analysed group."""

    per_variable: dict[str, AlphaResult]
    pairwise: dict[str, dict[tuple[int, int], float | None]]
    coder_names: dict[int, str]
    scope: str  # "reportable" | "diagnostic"
    coder_group: str  # "llm" | "llm+mensch"


# --------------------------------------------------------------------------- #
# Matrix construction
# --------------------------------------------------------------------------- #
def _cell(row: Mapping, key: str):
    """Read ``key`` from a coding mapping (``dict`` or ``sqlite3.Row``)."""
    return row[key]


def _encode_value(value, typ: str, cat_index: dict[str, int] | None) -> float:
    """Encode one stored TEXT value into the numeric form krippendorff needs."""
    if typ == "ordinal":
        # Ordinal values are stored as the decimal string of an int ("2").
        return float(int(value))
    # Nominal: map the category string to its stable index in codebook order.
    key = str(value)
    if cat_index is None or key not in cat_index:
        raise ValueError(
            f"Unbekannte nominale Kategorie '{value}' – nicht im Codebuch enthalten."
        )
    return float(cat_index[key])


def build_matrix(
    codings: Sequence[Mapping],
    *,
    variable: str,
    coder_ids: list[int],
    typ: str,
    categories: list[str] | None = None,
) -> tuple[np.ndarray, list[int]]:
    """Build a ``(coders x units)`` numeric matrix from coding mappings.

    Only valid codings for ``variable`` with ``repeat_index == 0`` from the
    given ``coder_ids`` are used. Rows follow the order of ``coder_ids``;
    columns are the segments seen (sorted, ascending). Empty cells are
    ``np.nan``. For nominal variables ``categories`` (the allowed values as
    strings, in codebook order) must be supplied; each value is mapped to its
    index. Returns ``(matrix, unit_segment_ids)``.
    """
    if typ == "nominal" and categories is None:
        raise ValueError(
            "build_matrix: nominale Variable erfordert die Kategorienliste "
            "'categories' (Codebuch-Reihenfolge)."
        )
    cat_index: dict[str, int] | None = None
    if categories is not None:
        cat_index = {str(c): i for i, c in enumerate(categories)}

    wanted = set(coder_ids)
    rows = [
        r
        for r in codings
        if _cell(r, "variable") == variable
        and int(_cell(r, "valid")) == 1
        and int(_cell(r, "repeat_index")) == 0
        and int(_cell(r, "coder_id")) in wanted
    ]

    unit_segment_ids = sorted({int(_cell(r, "segment_id")) for r in rows})
    col_of = {sid: i for i, sid in enumerate(unit_segment_ids)}
    row_of = {cid: i for i, cid in enumerate(coder_ids)}

    matrix = np.full((len(coder_ids), len(unit_segment_ids)), np.nan, dtype=float)
    for r in rows:
        cid = int(_cell(r, "coder_id"))
        sid = int(_cell(r, "segment_id"))
        matrix[row_of[cid], col_of[sid]] = _encode_value(
            _cell(r, "value"), typ, cat_index
        )
    return matrix, unit_segment_ids


# --------------------------------------------------------------------------- #
# Core metrics
# --------------------------------------------------------------------------- #
def krippendorff_alpha(matrix: np.ndarray, level_of_measurement: str) -> float | None:
    """Krippendorff's alpha for a ``(coders x units)`` matrix, or ``None``.

    ``None`` is returned for every undefined case (fewer than two coders, no
    unit rated by at least two coders, or the library raising / returning NaN)
    so callers never crash on degenerate data.
    """
    matrix = np.asarray(matrix, dtype=float)
    if matrix.ndim != 2 or matrix.shape[0] < 2 or matrix.shape[1] < 1:
        return None
    # At least one unit needs two or more non-missing ratings.
    coverage = np.sum(~np.isnan(matrix), axis=0)
    if not np.any(coverage >= 2):
        return None
    try:
        value = krippendorff.alpha(
            reliability_data=matrix, level_of_measurement=level_of_measurement
        )
    except Exception:
        return None
    if value is None:
        return None
    value = float(value)
    if np.isnan(value):
        return None
    return value


def percent_agreement(matrix: np.ndarray) -> float | None:
    """Mean pairwise agreement over units rated by at least two coders.

    For every qualifying unit each coder pair contributes ``1`` if the two
    ratings are equal, else ``0``; the overall mean is returned. ``None`` when
    no unit has two or more ratings.
    """
    matrix = np.asarray(matrix, dtype=float)
    if matrix.ndim != 2 or matrix.shape[1] < 1:
        return None
    hits = 0
    total = 0
    for u in range(matrix.shape[1]):
        col = matrix[:, u]
        vals = col[~np.isnan(col)]
        if vals.size < 2:
            continue
        for a, b in combinations(vals, 2):
            total += 1
            if a == b:
                hits += 1
    if total == 0:
        return None
    return hits / total


def pairwise_alpha(
    codings: Sequence[Mapping],
    *,
    variable: str,
    coder_ids: list[int],
    typ: str,
    categories: list[str] | None = None,
) -> dict[tuple[int, int], float | None]:
    """Krippendorff's alpha for every two-coder submatrix (identity-keyed)."""
    result: dict[tuple[int, int], float | None] = {}
    for a, b in combinations(coder_ids, 2):
        matrix, _ = build_matrix(
            codings,
            variable=variable,
            coder_ids=[a, b],
            typ=typ,
            categories=categories,
        )
        result[(a, b)] = krippendorff_alpha(matrix, typ)
    return result


def bootstrap_ci(
    matrix: np.ndarray,
    level: str,
    *,
    n: int = 1000,
    seed: int = 12345,
    alpha_level: float = 0.05,
) -> tuple[float | None, float | None]:
    """Percentile bootstrap CI for alpha by resampling UNITS (columns).

    Uses ``np.random.default_rng(seed)`` so the interval is reproducible.
    Resampled draws whose alpha is undefined are skipped. Returns the
    ``(alpha_level/2, 1 - alpha_level/2)`` percentiles, or ``(None, None)`` when
    no defined draw is obtained.
    """
    matrix = np.asarray(matrix, dtype=float)
    if matrix.ndim != 2 or matrix.shape[0] < 2 or matrix.shape[1] < 1:
        return (None, None)
    rng = np.random.default_rng(seed)
    n_units = matrix.shape[1]
    draws: list[float] = []
    for _ in range(n):
        idx = rng.integers(0, n_units, size=n_units)
        value = krippendorff_alpha(matrix[:, idx], level)
        if value is not None:
            draws.append(value)
    if not draws:
        return (None, None)
    low = float(np.percentile(draws, 100.0 * (alpha_level / 2.0)))
    high = float(np.percentile(draws, 100.0 * (1.0 - alpha_level / 2.0)))
    return (low, high)


# --------------------------------------------------------------------------- #
# High-level report (DB-backed)
# --------------------------------------------------------------------------- #
def reliability_report(
    db: "Database",
    codebuch: "Codebuch",
    *,
    prompt_version_id: int,
    segment_ids: set[int] | None,
    coder_types: list[str],
    n_bootstrap: int = 1000,
    seed: int = 12345,
    scope: str = "reportable",
) -> ReliabilityReport:
    """Compute per-variable reliability for one coder group over a segment set.

    ``segment_ids=None`` uses all segments; otherwise only the given segments
    (the reportable random sample vs. the diagnostic dissent-inclusive set).
    ``coder_types`` restricts the coders (``["llm"]`` for LLM-only,
    ``["llm", "human"]`` for the human-vs-LLM comparison). The ``scope`` label
    is carried through verbatim so a diagnostic result is never mislabelled as
    reportable; ``coder_group`` is derived from ``coder_types``.
    """
    per_variable: dict[str, AlphaResult] = {}
    pairwise: dict[str, dict[tuple[int, int], float | None]] = {}
    coder_names: dict[int, str] = {}

    for var in codebuch.variablen:
        rows = db.codings_for_reliability(
            prompt_version_id=prompt_version_id,
            variable=var.name,
            coder_types=coder_types,
            segment_ids=segment_ids,
        )
        coder_ids = sorted({int(r["coder_id"]) for r in rows})
        for r in rows:
            coder_names[int(r["coder_id"])] = r["coder_name"]

        categories = var.erlaubte_werte_str() if var.typ == "nominal" else None
        matrix, _ = build_matrix(
            rows,
            variable=var.name,
            coder_ids=coder_ids,
            typ=var.typ,
            categories=categories,
        )
        alpha = krippendorff_alpha(matrix, var.typ)
        pa = percent_agreement(matrix)
        if alpha is None:
            ci_low, ci_high = None, None
        else:
            ci_low, ci_high = bootstrap_ci(
                matrix, var.typ, n=n_bootstrap, seed=seed
            )

        per_variable[var.name] = AlphaResult(
            variable=var.name,
            messniveau=var.typ,
            alpha=alpha,
            n_units=int(matrix.shape[1]),
            n_coders=int(matrix.shape[0]),
            percent_agreement=pa,
            ci_low=ci_low,
            ci_high=ci_high,
        )
        pairwise[var.name] = pairwise_alpha(
            rows,
            variable=var.name,
            coder_ids=coder_ids,
            typ=var.typ,
            categories=categories,
        )

    coder_group = "llm+mensch" if "human" in coder_types else "llm"
    return ReliabilityReport(
        per_variable=per_variable,
        pairwise=pairwise,
        coder_names=coder_names,
        scope=scope,
        coder_group=coder_group,
    )


# --------------------------------------------------------------------------- #
# Confusion matrix + precision/recall/F1 (per category)
# --------------------------------------------------------------------------- #
@dataclass
class KategorieMetrik:
    """Precision/recall/F1/support for a single category of a confusion matrix."""

    kategorie: str  # category value string (codebook order)
    precision: float | None  # None when the denominator is 0 (undefined -> "–")
    recall: float | None
    f1: float | None
    support: int  # reference (row) count for the category


@dataclass
class ConfusionResult:
    """One confusion matrix (reference vs. one prediction coder) for a variable."""

    variable: str
    ref_label: str  # localized display label of the reference side (caller-provided)
    pred_coder_id: int
    pred_coder_name: str
    categories: list[str]  # Variable.erlaubte_werte_str() order
    matrix: list[list[int]]  # rows = reference, cols = prediction, counts
    n_pairs: int
    accuracy: float | None  # trace / n_pairs, None when n_pairs == 0
    per_category: list[KategorieMetrik]


def precision_recall_f1(
    matrix: list[list[int]], categories: list[str]
) -> tuple[list[KategorieMetrik], float | None]:
    """Per-category precision/recall/F1 (+ overall accuracy) for a confusion matrix.

    ``matrix`` is ``rows = reference, cols = prediction`` counts. For category
    ``c`` at index ``i``: ``tp = matrix[i][i]``, ``colsum`` is the column total
    (all references predicted as ``c``), ``rowsum`` the row total (all true
    ``c`` cases). ``precision = tp/colsum``, ``recall = tp/rowsum``; a zero
    denominator yields ``None`` (undefined, never ``0.0``). ``f1`` is the
    harmonic mean, ``None`` when either component is ``None`` or both are ``0``.
    ``support`` is ``rowsum``. Accuracy is ``trace / n_pairs``, ``None`` for an
    empty matrix.
    """
    per_category: list[KategorieMetrik] = []
    for i, cat in enumerate(categories):
        tp = matrix[i][i]
        colsum = sum(row[i] for row in matrix)
        rowsum = sum(matrix[i])
        precision = tp / colsum if colsum else None
        recall = tp / rowsum if rowsum else None
        if precision is not None and recall is not None and (precision + recall) > 0:
            f1: float | None = 2 * precision * recall / (precision + recall)
        else:
            f1 = None
        per_category.append(
            KategorieMetrik(
                kategorie=cat,
                precision=precision,
                recall=recall,
                f1=f1,
                support=rowsum,
            )
        )
    n_pairs = sum(sum(row) for row in matrix)
    trace = sum(matrix[i][i] for i in range(len(matrix)))
    accuracy = trace / n_pairs if n_pairs else None
    return per_category, accuracy


def confusion_matrix(
    codings: Sequence[Mapping],
    *,
    variable: str,
    ref_coder_ids: list[int],
    pred_coder_id: int,
    categories: list[str],
    ref_label: str,
    pred_coder_name: str,
    segment_ids: set[int] | None = None,
) -> ConfusionResult | None:
    """Confusion matrix of one prediction coder against a set of reference coders.

    Only valid codings for ``variable`` with ``repeat_index == 0`` are used;
    ``segment_ids`` (if given) further restricts the segments. **Pairing rule:**
    for every segment on which the prediction coder produced a value, one
    observation is emitted per reference coder that also produced a value on the
    same segment — several reference coders on a segment therefore yield several
    pairs. Each pair increments ``matrix[ref_index][pred_index]`` (rows =
    reference, cols = prediction) in ``categories`` order. Any encountered value
    not in ``categories`` raises ``ValueError`` (a dev invariant, same policy as
    ``build_matrix``). Returns ``None`` when the matrix has zero pairs.
    """
    cat_index = {str(c): i for i, c in enumerate(categories)}
    ref_set = set(ref_coder_ids)

    # value_of[(segment_id, coder_id)] -> value string, for the coders involved.
    value_of: dict[tuple[int, int], str] = {}
    segments_seen: set[int] = set()
    for r in codings:
        if _cell(r, "variable") != variable:
            continue
        if int(_cell(r, "valid")) != 1:
            continue
        if int(_cell(r, "repeat_index")) != 0:
            continue
        sid = int(_cell(r, "segment_id"))
        if segment_ids is not None and sid not in segment_ids:
            continue
        cid = int(_cell(r, "coder_id"))
        if cid != pred_coder_id and cid not in ref_set:
            continue
        value = str(_cell(r, "value"))
        if value not in cat_index:
            raise ValueError(
                f"confusion_matrix: value {value!r} for variable {variable!r} "
                "is not in the given categories."
            )
        value_of[(sid, cid)] = value
        segments_seen.add(sid)

    k = len(categories)
    matrix = [[0] * k for _ in range(k)]
    n_pairs = 0
    for sid in segments_seen:
        pred_value = value_of.get((sid, pred_coder_id))
        if pred_value is None:
            continue
        pj = cat_index[pred_value]
        for rc in ref_coder_ids:
            ref_value = value_of.get((sid, rc))
            if ref_value is None:
                continue
            ri = cat_index[ref_value]
            matrix[ri][pj] += 1
            n_pairs += 1

    if n_pairs == 0:
        return None

    per_category, accuracy = precision_recall_f1(matrix, categories)
    return ConfusionResult(
        variable=variable,
        ref_label=ref_label,
        pred_coder_id=pred_coder_id,
        pred_coder_name=pred_coder_name,
        categories=list(categories),
        matrix=matrix,
        n_pairs=n_pairs,
        accuracy=accuracy,
        per_category=per_category,
    )


def confusion_report(
    db: "Database",
    codebuch: "Codebuch",
    *,
    prompt_version_id: int,
    ref_coder_ids: list[int],
    pred_coder_ids: list[int],
    segment_ids: set[int] | None,
    ref_label: str,
) -> list[ConfusionResult]:
    """Confusion matrices for every (variable x prediction coder) combination.

    Codings are read once per variable via ``db.codings_for_reliability`` (all
    coder types, restricted to ``segment_ids``); the prediction coder name comes
    from ``db.get_coder``. Combinations that produce no pairs are skipped.
    """
    results: list[ConfusionResult] = []
    for var in codebuch.variablen:
        categories = var.erlaubte_werte_str()
        rows = db.codings_for_reliability(
            prompt_version_id=prompt_version_id,
            variable=var.name,
            coder_types=None,
            segment_ids=segment_ids,
        )
        for pred_id in pred_coder_ids:
            coder = db.get_coder(pred_id)
            result = confusion_matrix(
                rows,
                variable=var.name,
                ref_coder_ids=ref_coder_ids,
                pred_coder_id=pred_id,
                categories=categories,
                ref_label=ref_label,
                pred_coder_name=coder["name"],
                segment_ids=segment_ids,
            )
            if result is not None:
                results.append(result)
    return results
