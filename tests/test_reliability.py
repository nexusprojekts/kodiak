"""Tests for kodiak.reliability.

Covers the canonical published krippendorff reference matrix, perfect
agreement, the string-category encoder in ``build_matrix``, percent agreement,
undefined-case guards, and reproducible bootstrap CIs. No DB / network needed:
the matrix helpers accept plain sequences of coding mappings.
"""

from __future__ import annotations

import krippendorff
import numpy as np
import pytest

from kodiak.reliability import (
    bootstrap_ci,
    build_matrix,
    krippendorff_alpha,
    pairwise_alpha,
    percent_agreement,
)

NAN = np.nan


def _canonical_matrix() -> np.ndarray:
    """The 3-coder x 15-unit reference matrix from the krippendorff docs."""
    a = [NAN, NAN, NAN, NAN, NAN, 3, 4, 1, 2, 1, 1, 3, 3, NAN, 3]
    b = [1, NAN, 2, 1, 3, 3, 4, 3, NAN, NAN, NAN, NAN, NAN, NAN, NAN]
    c = [NAN, NAN, 2, 1, 3, 4, 4, NAN, 2, 1, 1, 3, 3, NAN, 4]
    return np.array([a, b, c], dtype=float)


# --------------------------------------------------------------------------- #
# Canonical reference values
# --------------------------------------------------------------------------- #
def test_canonical_nominal_and_interval():
    matrix = _canonical_matrix()
    assert krippendorff_alpha(matrix, "nominal") == pytest.approx(
        0.6913580246913580, rel=1e-6
    )
    assert krippendorff_alpha(matrix, "interval") == pytest.approx(
        0.8108453680823531, rel=1e-6
    )


def test_orientation_is_coders_by_units():
    # A transposed (units x coders) matrix would silently give a wrong alpha,
    # so the canonical value doubles as an orientation guard.
    matrix = _canonical_matrix()
    transposed = matrix.T
    assert krippendorff_alpha(transposed, "nominal") != pytest.approx(
        0.6913580246913580, rel=1e-6
    )


# --------------------------------------------------------------------------- #
# Perfect agreement
# --------------------------------------------------------------------------- #
def test_perfect_agreement_alpha_one():
    matrix = np.array([[0, 1, 2, 1], [0, 1, 2, 1]], dtype=float)
    assert krippendorff_alpha(matrix, "nominal") == pytest.approx(1.0)
    assert krippendorff_alpha(matrix, "ordinal") == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# build_matrix + encoder
# --------------------------------------------------------------------------- #
def _coding(seg, coder, value, variable, *, valid=1, repeat_index=0):
    return {
        "segment_id": seg,
        "coder_id": coder,
        "value": value,
        "variable": variable,
        "valid": valid,
        "repeat_index": repeat_index,
    }


def test_build_matrix_nominal_encoding_and_missing_cells():
    categories = ["a", "b", "c"]  # codebook order -> indices 0,1,2
    codings = [
        _coding(10, 1, "a", "fokus"),
        _coding(10, 2, "b", "fokus"),
        _coding(20, 1, "c", "fokus"),
        # coder 2 did NOT rate segment 20 -> that cell must be nan
    ]
    matrix, units = build_matrix(
        codings, variable="fokus", coder_ids=[1, 2], typ="nominal", categories=categories
    )
    assert units == [10, 20]
    assert matrix.shape == (2, 2)
    # row 0 = coder 1, columns follow sorted segment ids [10, 20]
    assert matrix[0, 0] == 0.0  # "a"
    assert matrix[0, 1] == 2.0  # "c"
    assert matrix[1, 0] == 1.0  # "b"
    assert np.isnan(matrix[1, 1])  # missing cell


def test_build_matrix_filters_invalid_and_repeats_and_variable():
    categories = ["a", "b"]
    codings = [
        _coding(1, 1, "a", "fokus"),
        _coding(1, 1, "b", "fokus", valid=0),  # invalid -> ignored
        _coding(1, 2, "b", "fokus", repeat_index=1),  # repeat -> ignored
        _coding(1, 2, "a", "andere"),  # other variable -> ignored
    ]
    matrix, units = build_matrix(
        codings, variable="fokus", coder_ids=[1, 2], typ="nominal", categories=categories
    )
    assert units == [1]
    assert matrix[0, 0] == 0.0
    assert np.isnan(matrix[1, 0])  # coder 2 has no valid, repeat0 fokus coding


def test_build_matrix_ordinal_matches_direct_krippendorff():
    codings = [
        _coding(1, 1, "0", "haltung"),
        _coding(1, 2, "1", "haltung"),
        _coding(2, 1, "2", "haltung"),
        _coding(2, 2, "2", "haltung"),
        _coding(3, 1, "1", "haltung"),
        _coding(3, 2, "0", "haltung"),
        _coding(4, 1, "2", "haltung"),
        _coding(4, 2, "2", "haltung"),
    ]
    matrix, units = build_matrix(
        codings, variable="haltung", coder_ids=[1, 2], typ="ordinal"
    )
    assert units == [1, 2, 3, 4]
    expected = np.array([[0, 2, 1, 2], [1, 2, 0, 2]], dtype=float)
    assert np.array_equal(matrix, expected)  # "2" -> 2 etc.

    direct = krippendorff.alpha(
        reliability_data=matrix, level_of_measurement="ordinal"
    )
    assert krippendorff_alpha(matrix, "ordinal") == pytest.approx(direct)


def test_build_matrix_unknown_nominal_category_raises():
    with pytest.raises(ValueError):
        build_matrix(
            [_coding(1, 1, "unbekannt", "fokus")],
            variable="fokus",
            coder_ids=[1],
            typ="nominal",
            categories=["a", "b"],
        )


# --------------------------------------------------------------------------- #
# percent_agreement
# --------------------------------------------------------------------------- #
def test_percent_agreement_hand_case():
    # 2 coders, 4 units, 3 of 4 agree -> 0.75
    matrix = np.array([[1, 1, 1, 1], [1, 1, 1, 2]], dtype=float)
    assert percent_agreement(matrix) == pytest.approx(0.75)


def test_percent_agreement_ignores_single_rated_units():
    matrix = np.array([[1, 2, NAN], [1, NAN, 3]], dtype=float)
    # only unit 0 has two ratings and they agree -> 1.0
    assert percent_agreement(matrix) == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# Undefined cases -> None, never crash
# --------------------------------------------------------------------------- #
def test_single_coder_alpha_none():
    matrix = np.array([[1, 2, 3, 4]], dtype=float)
    assert krippendorff_alpha(matrix, "nominal") is None
    assert bootstrap_ci(matrix, "nominal", n=10) == (None, None)


def test_no_overlap_alpha_none():
    matrix = np.array([[1, 2, NAN, NAN], [NAN, NAN, 1, 2]], dtype=float)
    assert krippendorff_alpha(matrix, "nominal") is None


def test_empty_matrix_alpha_none():
    matrix = np.empty((2, 0), dtype=float)
    assert krippendorff_alpha(matrix, "nominal") is None
    assert percent_agreement(matrix) is None


# --------------------------------------------------------------------------- #
# pairwise_alpha
# --------------------------------------------------------------------------- #
def test_pairwise_alpha_keys_and_values():
    codings = [
        _coding(1, 1, "0", "haltung"),
        _coding(1, 2, "0", "haltung"),
        _coding(1, 3, "2", "haltung"),
        _coding(2, 1, "1", "haltung"),
        _coding(2, 2, "1", "haltung"),
        _coding(2, 3, "0", "haltung"),
    ]
    pw = pairwise_alpha(codings, variable="haltung", coder_ids=[1, 2, 3], typ="ordinal")
    assert set(pw.keys()) == {(1, 2), (1, 3), (2, 3)}
    # coders 1 and 2 agree perfectly on both units -> alpha 1.0
    assert pw[(1, 2)] == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# bootstrap_ci
# --------------------------------------------------------------------------- #
def test_bootstrap_ci_reproducible_and_brackets_point():
    matrix = _canonical_matrix()
    point = krippendorff_alpha(matrix, "nominal")
    first = bootstrap_ci(matrix, "nominal", n=300, seed=999)
    second = bootstrap_ci(matrix, "nominal", n=300, seed=999)
    assert first == second  # deterministic given the seed
    low, high = first
    assert low is not None and high is not None
    assert low <= high
    # the point estimate lies within a generous bracket of the CI
    assert low - 0.2 <= point <= high + 0.2
