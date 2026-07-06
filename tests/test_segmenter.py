"""Tests for kodiak.segmenter.

Covers every strategy plus the deterministic ``absaetze`` merge rule. The core
invariant checked throughout is ``original_text[s.char_start:s.char_end] == s.text``.
"""

from __future__ import annotations

import pytest

from kodiak.config import KodiakError
from kodiak.i18n import t
from kodiak.segmenter import (
    Segment,
    SegmentierungFehler,
    segment,
    warne_lange_segmente,
)


def _assert_offsets(text: str, segments: list[Segment]) -> None:
    """Every segment's slice of the original text must equal its ``text``."""
    for s in segments:
        assert text[s.char_start : s.char_end] == s.text


def _assert_positions(segments: list[Segment]) -> None:
    """Positions must be 0, 1, 2, ... in emit order."""
    assert [s.position for s in segments] == list(range(len(segments)))


# --------------------------------------------------------------------------- #
# ganzer_text
# --------------------------------------------------------------------------- #

def test_ganzer_text_single_segment():
    text = "Ein kurzer Beispieltext mit Umlauten: äöü ß."
    segs = segment(text, "ganzer_text")
    assert len(segs) == 1
    s = segs[0]
    assert s.position == 0
    assert s.char_start == 0
    assert s.char_end == len(text)
    assert s.text == text
    _assert_offsets(text, segs)


def test_ganzer_text_empty():
    segs = segment("", "ganzer_text")
    assert len(segs) == 1
    assert segs[0].char_start == 0
    assert segs[0].char_end == 0
    assert segs[0].text == ""


# --------------------------------------------------------------------------- #
# absaetze
# --------------------------------------------------------------------------- #

def test_absaetze_three_paragraphs():
    p1 = "A" * 250
    p2 = "B" * 250
    p3 = "C" * 250
    text = f"{p1}\n\n{p2}\n\n{p3}"
    segs = segment(text, "absaetze", min_zeichen=200)
    assert len(segs) == 3
    _assert_positions(segs)
    _assert_offsets(text, segs)
    assert segs[0].text == p1
    assert segs[1].text == p2
    assert segs[2].text == p3


def test_absaetze_offsets_with_varied_blank_lines():
    # Separator variants: "\n\n" and "\n \n" (whitespace inside the blank line).
    p1 = "Erster Absatz " * 20  # comfortably >= 200 chars
    p2 = "Zweiter Absatz " * 20
    text = f"{p1}\n \n{p2}"
    segs = segment(text, "absaetze", min_zeichen=200)
    assert len(segs) == 2
    _assert_offsets(text, segs)
    _assert_positions(segs)


def test_absaetze_merge_short_into_group():
    # First paragraph is far below a large min_zeichen -> it must absorb the next.
    p1 = "Kurz."
    p2 = "Etwas laenger, aber immer noch unter der Schwelle."
    text = f"{p1}\n\n{p2}"
    segs = segment(text, "absaetze", min_zeichen=10_000)
    assert len(segs) == 1
    s = segs[0]
    assert s.position == 0
    assert s.char_start == 0
    assert s.char_end == len(text)
    # The merged segment spans both paragraphs including the blank-line separator.
    assert s.text == text
    _assert_offsets(text, segs)


def test_absaetze_trailing_short_merges_into_previous():
    long_para = "X" * 300
    short_tail = "Rest."
    text = f"{long_para}\n\n{short_tail}"
    segs = segment(text, "absaetze", min_zeichen=200)
    # The long paragraph alone satisfies min_zeichen; the short trailing group
    # is folded back into the previous segment instead of standing alone.
    assert len(segs) == 1
    s = segs[0]
    assert s.char_start == 0
    assert s.char_end == len(text)
    assert s.text == text
    assert short_tail in s.text
    _assert_offsets(text, segs)


def test_absaetze_single_short_text_stays_one_segment():
    # Whole text below min_zeichen, nothing to merge into -> one segment.
    text = "Nur ein kurzer Absatz."
    segs = segment(text, "absaetze", min_zeichen=10_000)
    assert len(segs) == 1
    assert segs[0].text == text
    _assert_offsets(text, segs)


def test_absaetze_leading_and_trailing_blank_lines_dropped():
    p1 = "A" * 250
    p2 = "B" * 250
    text = f"\n\n{p1}\n\n{p2}\n\n"
    segs = segment(text, "absaetze", min_zeichen=200)
    assert len(segs) == 2
    _assert_offsets(text, segs)
    assert segs[0].text == p1
    assert segs[1].text == p2


def test_absaetze_empty_text_returns_no_segments():
    assert segment("", "absaetze") == []
    assert segment("   \n\n  \n\n ", "absaetze") == []


# --------------------------------------------------------------------------- #
# regex
# --------------------------------------------------------------------------- #

def test_regex_split_offsets():
    text = "Alpha---Beta---Gamma"
    segs = segment(text, "regex", regex="-{3}")
    assert [s.text for s in segs] == ["Alpha", "Beta", "Gamma"]
    _assert_positions(segs)
    _assert_offsets(text, segs)


def test_regex_leading_separator_dropped():
    text = "###Kopf###Rumpf"
    segs = segment(text, "regex", regex="#{3}")
    assert [s.text for s in segs] == ["Kopf", "Rumpf"]
    _assert_offsets(text, segs)


def test_regex_missing_pattern_raises():
    with pytest.raises(SegmentierungFehler):
        segment("irgendetwas", "regex")


def test_regex_invalid_pattern_raises():
    with pytest.raises(SegmentierungFehler):
        segment("text", "regex", regex="(")


# --------------------------------------------------------------------------- #
# unsupported / unknown strategies
# --------------------------------------------------------------------------- #

def test_zusammenhaengend_not_available():
    with pytest.raises(SegmentierungFehler) as exc:
        segment("text", "zusammenhaengend")
    # Message comes from the i18n catalog (EN by default in tests).
    assert str(exc.value) == t("error.segmenter.zusammenhaengend_v2")
    assert "zusammenhaengend" in str(exc.value)


def test_unknown_strategy_raises():
    with pytest.raises(SegmentierungFehler) as exc:
        segment("text", "satzweise")
    assert str(exc.value) == t("error.segmenter.unknown_strategy", strategie="satzweise")
    assert "satzweise" in str(exc.value)


def test_segmentierungfehler_is_kodiak_error():
    assert issubclass(SegmentierungFehler, KodiakError)


# --------------------------------------------------------------------------- #
# warne_lange_segmente
# --------------------------------------------------------------------------- #

def test_warne_lange_segmente():
    segs = [
        Segment(0, 0, 10, "x" * 10),
        Segment(1, 10, 40_010, "y" * 40_000),
        Segment(2, 40_010, 40_015, "z" * 5),
    ]
    assert warne_lange_segmente(segs, max_zeichen=24_000) == [1]
    assert warne_lange_segmente(segs, max_zeichen=100_000) == []
