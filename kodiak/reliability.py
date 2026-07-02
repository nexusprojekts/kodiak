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
