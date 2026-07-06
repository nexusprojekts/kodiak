"""Tests for kodiak.reliability.

Covers the canonical published krippendorff reference matrix, perfect
agreement, the string-category encoder in ``build_matrix``, percent agreement,
undefined-case guards, and reproducible bootstrap CIs. No DB / network needed:
the matrix helpers accept plain sequences of coding mappings.
"""

from __future__ import annotations

import types

import krippendorff
import numpy as np
import pytest

from kodiak.config import Codebuch, Kategorie, Variable
from kodiak.db import Database
from kodiak.reliability import (
    bootstrap_ci,
    build_matrix,
    confusion_matrix,
    confusion_report,
    krippendorff_alpha,
    pairwise_alpha,
    percent_agreement,
    precision_recall_f1,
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


# --------------------------------------------------------------------------- #
# precision_recall_f1
# --------------------------------------------------------------------------- #
def test_precision_recall_f1_hand_computed_3x3():
    # rows = reference, cols = prediction
    matrix = [
        [5, 1, 0],  # ref a, row sum 6
        [2, 3, 1],  # ref b, row sum 6
        [0, 1, 4],  # ref c, row sum 5
    ]
    categories = ["a", "b", "c"]
    # column sums: a = 7, b = 5, c = 5 ; diagonal tp: 5, 3, 4
    # precision = tp/colsum: a = 5/7, b = 3/5, c = 4/5
    # recall    = tp/rowsum: a = 5/6, b = 3/6 = 1/2, c = 4/5
    # f1 = 2*tp/(colsum+rowsum): a = 10/13, b = 6/11, c = 8/10
    # support = rowsum: 6, 6, 5 ; accuracy = trace/n = (5+3+4)/17 = 12/17
    metrics, accuracy = precision_recall_f1(matrix, categories)
    assert [m.kategorie for m in metrics] == ["a", "b", "c"]
    assert metrics[0].precision == pytest.approx(5 / 7)
    assert metrics[1].precision == pytest.approx(3 / 5)
    assert metrics[2].precision == pytest.approx(4 / 5)
    assert metrics[0].recall == pytest.approx(5 / 6)
    assert metrics[1].recall == pytest.approx(1 / 2)
    assert metrics[2].recall == pytest.approx(4 / 5)
    assert metrics[0].f1 == pytest.approx(10 / 13)
    assert metrics[1].f1 == pytest.approx(6 / 11)
    assert metrics[2].f1 == pytest.approx(8 / 10)
    assert [m.support for m in metrics] == [6, 6, 5]
    assert accuracy == pytest.approx(12 / 17)


def test_precision_recall_f1_all_zero_denominators_are_none():
    metrics, accuracy = precision_recall_f1([[0, 0], [0, 0]], ["x", "y"])
    assert accuracy is None  # n_pairs == 0
    for m in metrics:
        assert m.precision is None
        assert m.recall is None
        assert m.f1 is None
        assert m.support == 0


def test_precision_recall_f1_recall_zero_vs_precision_none():
    # ref x always predicted x (correct); ref y always predicted x (misclassified).
    matrix = [
        [2, 0],  # ref x
        [1, 0],  # ref y
    ]
    metrics, accuracy = precision_recall_f1(matrix, ["x", "y"])
    # x: precision 2/3, recall 2/2 = 1.0, f1 = 2*2/(3+2) = 0.8, support 2
    assert metrics[0].precision == pytest.approx(2 / 3)
    assert metrics[0].recall == pytest.approx(1.0)
    assert metrics[0].f1 == pytest.approx(0.8)
    assert metrics[0].support == 2
    # y: never predicted -> precision None (undefined, not 0.0);
    #    referenced once, 0 correct -> recall 0.0 ; f1 None because precision None
    assert metrics[1].precision is None
    assert metrics[1].recall == pytest.approx(0.0)
    assert metrics[1].f1 is None
    assert metrics[1].support == 1
    assert accuracy == pytest.approx(2 / 3)


# --------------------------------------------------------------------------- #
# confusion_matrix
# --------------------------------------------------------------------------- #
def _cf_codings():
    # variable "haltung", categories ["0","1","2"]; ref coders 1 & 2, pred coder 3.
    return [
        _coding(10, 1, "0", "haltung"),
        _coding(10, 2, "1", "haltung"),
        _coding(10, 3, "0", "haltung"),  # pred present -> two pairs on segment 10
        _coding(20, 1, "2", "haltung"),
        _coding(20, 3, "2", "haltung"),  # only ref 1 present -> one pair on segment 20
        _coding(30, 1, "1", "haltung"),
        _coding(30, 2, "1", "haltung"),  # pred absent on segment 30 -> no pairs
    ]


def test_confusion_matrix_two_ref_coders_two_pairs_per_segment():
    res = confusion_matrix(
        _cf_codings(),
        variable="haltung",
        ref_coder_ids=[1, 2],
        pred_coder_id=3,
        categories=["0", "1", "2"],
        ref_label="Human",
        pred_coder_name="modell-x",
    )
    assert res is not None
    # seg10 emits (ref0,pred0) and (ref1,pred0); seg20 emits (ref2,pred2)
    assert res.matrix == [
        [1, 0, 0],
        [1, 0, 0],
        [0, 0, 1],
    ]
    assert res.n_pairs == 3
    assert res.accuracy == pytest.approx(2 / 3)  # trace 2 over 3 pairs
    assert res.categories == ["0", "1", "2"]
    assert res.ref_label == "Human"
    assert res.pred_coder_id == 3
    assert res.pred_coder_name == "modell-x"
    assert [m.kategorie for m in res.per_category] == ["0", "1", "2"]


def test_confusion_matrix_segment_ids_restriction():
    res = confusion_matrix(
        _cf_codings(),
        variable="haltung",
        ref_coder_ids=[1, 2],
        pred_coder_id=3,
        categories=["0", "1", "2"],
        ref_label="Human",
        pred_coder_name="m",
        segment_ids={10},
    )
    assert res.n_pairs == 2  # only segment 10 counts
    assert res.matrix == [
        [1, 0, 0],
        [1, 0, 0],
        [0, 0, 0],
    ]


def test_confusion_matrix_excludes_invalid_and_repeat_rows():
    codings = _cf_codings() + [
        _coding(10, 3, "2", "haltung", valid=0),         # invalid -> ignored
        _coding(20, 2, "0", "haltung", repeat_index=1),  # repeat -> ignored
    ]
    res = confusion_matrix(
        codings,
        variable="haltung",
        ref_coder_ids=[1, 2],
        pred_coder_id=3,
        categories=["0", "1", "2"],
        ref_label="Human",
        pred_coder_name="m",
    )
    # identical to the clean case -> the extra rows were filtered out
    assert res.matrix == [[1, 0, 0], [1, 0, 0], [0, 0, 1]]
    assert res.n_pairs == 3


def test_confusion_matrix_unknown_value_raises():
    codings = [
        _coding(10, 1, "0", "haltung"),
        _coding(10, 3, "9", "haltung"),  # "9" not in categories -> dev invariant
    ]
    with pytest.raises(ValueError):
        confusion_matrix(
            codings,
            variable="haltung",
            ref_coder_ids=[1],
            pred_coder_id=3,
            categories=["0", "1", "2"],
            ref_label="Human",
            pred_coder_name="m",
        )


def test_confusion_matrix_zero_pairs_returns_none():
    codings = [
        _coding(10, 3, "0", "haltung"),  # pred only, no ref on segment 10
        _coding(20, 1, "1", "haltung"),  # ref only, no pred on segment 20
    ]
    res = confusion_matrix(
        codings,
        variable="haltung",
        ref_coder_ids=[1],
        pred_coder_id=3,
        categories=["0", "1", "2"],
        ref_label="Human",
        pred_coder_name="m",
    )
    assert res is None


# --------------------------------------------------------------------------- #
# confusion_report (DB-backed)
# --------------------------------------------------------------------------- #
def _seg(position, char_start, char_end, text):
    """Duck-typed Segment (avoid importing kodiak.segmenter)."""
    return types.SimpleNamespace(
        position=position, char_start=char_start, char_end=char_end, text=text
    )


def test_confusion_report_over_mini_db(tmp_path):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    pv = db.get_or_create_prompt_version(hash="h", template_text="T", codebook_yaml="Y")
    h1 = db.get_or_create_coder(type="human", name="anna")
    m1 = db.get_or_create_coder(type="llm", name="modell-1")
    m2 = db.get_or_create_coder(type="llm", name="modell-2")
    run = db.create_run(coder_id=m1, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="abcd", meta={})
    (s1,) = db.insert_segments(doc, [_seg(0, 0, 2, "ab")])
    (s2,) = db.insert_segments(doc, [_seg(1, 2, 4, "cd")])

    def code(seg, coder, var, value):
        db.insert_coding(
            segment_id=seg,
            coder_id=coder,
            run_id=run,
            prompt_version_id=pv,
            variable=var,
            value=value,
            quotes=[],
            rationale=None,
            raw_response="",
            valid=True,
            error=None,
        )

    # haltung (ordinal 0/1/2): m1 matches human, m2 disagrees on s1
    code(s1, h1, "haltung", "0"); code(s1, m1, "haltung", "0"); code(s1, m2, "haltung", "1")
    code(s2, h1, "haltung", "2"); code(s2, m1, "haltung", "2"); code(s2, m2, "haltung", "2")
    # fokus (nominal a/b): m1 matches human, m2 disagrees on s1
    code(s1, h1, "fokus", "a"); code(s1, m1, "fokus", "a"); code(s1, m2, "fokus", "b")
    code(s2, h1, "fokus", "b"); code(s2, m1, "fokus", "b"); code(s2, m2, "fokus", "b")

    codebuch = Codebuch(
        variablen=[
            Variable(
                name="haltung",
                typ="ordinal",
                kategorien=[
                    Kategorie(wert=0, label="contra"),
                    Kategorie(wert=1, label="neutral"),
                    Kategorie(wert=2, label="pro"),
                ],
            ),
            Variable(
                name="fokus",
                typ="nominal",
                kategorien=[
                    Kategorie(wert="a", label="A"),
                    Kategorie(wert="b", label="B"),
                ],
            ),
        ]
    )

    results = confusion_report(
        db,
        codebuch,
        prompt_version_id=pv,
        ref_coder_ids=[h1],
        pred_coder_ids=[m1, m2],
        segment_ids=None,
        ref_label="Mensch",
    )
    db.close()

    assert len(results) == 4
    # order: variables in codebook order, pred coders in the given order
    assert [(r.variable, r.pred_coder_id) for r in results] == [
        ("haltung", m1),
        ("haltung", m2),
        ("fokus", m1),
        ("fokus", m2),
    ]
    assert all(r.ref_label == "Mensch" for r in results)

    by_key = {(r.variable, r.pred_coder_id): r for r in results}
    hm1 = by_key[("haltung", m1)]
    assert hm1.pred_coder_name == "modell-1"
    assert hm1.categories == ["0", "1", "2"]
    assert hm1.n_pairs == 2
    assert hm1.accuracy == pytest.approx(1.0)          # both segments match
    assert by_key[("haltung", m2)].accuracy == pytest.approx(0.5)  # one of two matches
    fm1 = by_key[("fokus", m1)]
    assert fm1.categories == ["a", "b"]
    assert fm1.accuracy == pytest.approx(1.0)
    assert by_key[("fokus", m2)].accuracy == pytest.approx(0.5)
