"""Segmentation strategies for splitting document text into codeable units.

Implements the M1 strategies described in ``docs/PROJEKTPLAN.md`` §8.2 and the
interface contract in ``docs/dev/M1_CONTRACT.md`` §1.5:

- ``ganzer_text``     : the whole text becomes a single segment.
- ``absaetze``        : split on blank lines, then deterministically merge
                        paragraphs shorter than ``min_zeichen``.
- ``regex``           : a user-supplied pattern marks separators; the segments
                        are the spans *between* the matches.
- ``zusammenhaengend`` : reserved for a future version (raises).

Every strategy preserves exact offsets into the original text, i.e. the
invariant ``original_text[s.char_start:s.char_end] == s.text`` holds for every
returned :class:`Segment`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kodiak.config import KodiakError


@dataclass
class Segment:
    """A codeable unit of a single document.

    ``char_start``/``char_end`` are offsets into the ORIGINAL document text so
    that ``original[char_start:char_end] == text`` always holds. ``position`` is
    the 0-based emit index of the segment within its document.
    """

    position: int
    char_start: int
    char_end: int
    text: str


class SegmentierungFehler(KodiakError):
    """Raised for unknown or unsupported segmentation strategies (German message)."""


# Blank-line separator: a newline, optional whitespace, another newline.
_ABSATZ_SEP = re.compile(r"\n\s*\n")


def segment(
    text: str,
    strategie: str,
    *,
    min_zeichen: int = 200,
    regex: str | None = None,
) -> list[Segment]:
    """Split ``text`` into :class:`Segment` objects according to ``strategie``.

    Parameters
    ----------
    text:
        The original document text. Offsets in the result index into it.
    strategie:
        One of ``"ganzer_text"``, ``"absaetze"``, ``"regex"``,
        ``"zusammenhaengend"``.
    min_zeichen:
        Minimum length (after ``str.strip``) of a segment for the ``absaetze``
        merge rule. Ignored by the other strategies.
    regex:
        Separator pattern, required for ``strategie == "regex"``.

    Raises
    ------
    SegmentierungFehler
        For unknown strategies, the not-yet-available ``zusammenhaengend``
        strategy, or a missing ``regex`` when ``strategie == "regex"``.
    """
    if strategie == "ganzer_text":
        return [Segment(position=0, char_start=0, char_end=len(text), text=text)]
    if strategie == "absaetze":
        return _segment_absaetze(text, min_zeichen)
    if strategie == "regex":
        if regex is None:
            raise SegmentierungFehler(
                "Für die Strategie 'regex' muss ein Trennmuster (regex) angegeben werden."
            )
        return _segment_regex(text, regex)
    if strategie == "zusammenhaengend":
        raise SegmentierungFehler(
            "Strategie 'zusammenhaengend' erst ab v2 verfügbar."
        )
    raise SegmentierungFehler(
        f"Unbekannte Segmentierungsstrategie '{strategie}' – erlaubt: "
        "ganzer_text, absaetze, regex, zusammenhaengend."
    )


def _content_spans(text: str, separator: re.Pattern[str]) -> list[tuple[int, int]]:
    """Return ``(start, end)`` spans of the content between ``separator`` matches.

    Whitespace-only spans (which occur e.g. at the very start/end of the text or
    between adjacent separators) are dropped, so offsets always point at real
    non-separator content.
    """
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in separator.finditer(text):
        spans.append((pos, m.start()))
        pos = m.end()
    spans.append((pos, len(text)))
    return [(s, e) for (s, e) in spans if text[s:e].strip()]


def _segment_absaetze(text: str, min_zeichen: int) -> list[Segment]:
    """Split on blank lines and merge paragraphs shorter than ``min_zeichen``.

    Deterministic merge rule (contract §1.5): walk paragraphs accumulating a
    group; while the group's stripped text is shorter than ``min_zeichen`` and
    more paragraphs remain, append the next paragraph. A group spans from the
    first paragraph's start to the last paragraph's end (including the blank
    lines merged in between), so the offset invariant holds. If the final
    leftover group is still too short, it is merged into the PREVIOUS emitted
    group instead of standing alone.
    """
    paras = _content_spans(text, _ABSATZ_SEP)
    if not paras:
        return []

    groups: list[tuple[int, int]] = []
    n = len(paras)
    i = 0
    while i < n:
        start = paras[i][0]
        end = paras[i][1]
        j = i
        while len(text[start:end].strip()) < min_zeichen and j + 1 < n:
            j += 1
            end = paras[j][1]
        groups.append((start, end))
        i = j + 1

    # Only the final group can still be short (it ran out of paragraphs to
    # absorb); fold it back into the previous emitted group if one exists.
    if len(groups) >= 2:
        last_start, last_end = groups[-1]
        if len(text[last_start:last_end].strip()) < min_zeichen:
            groups.pop()
            prev_start, _ = groups[-1]
            groups[-1] = (prev_start, last_end)

    return [
        Segment(position=idx, char_start=s, char_end=e, text=text[s:e])
        for idx, (s, e) in enumerate(groups)
    ]


def _segment_regex(text: str, regex: str) -> list[Segment]:
    """Treat ``regex`` matches as separators; emit the spans between them."""
    try:
        pattern = re.compile(regex)
    except re.error as exc:
        raise SegmentierungFehler(
            f"Ungültiges Trennmuster (regex): {exc}"
        ) from exc
    spans = _content_spans(text, pattern)
    return [
        Segment(position=idx, char_start=s, char_end=e, text=text[s:e])
        for idx, (s, e) in enumerate(spans)
    ]


def warne_lange_segmente(
    segments: list[Segment], *, max_zeichen: int = 24000
) -> list[int]:
    """Return the ``position`` values of segments longer than ``max_zeichen``.

    Pure helper (no I/O); the caller is expected to log a German warning. Very
    long segments are not a hard error (edge case §10), only a heads-up that a
    single unit may be expensive or exceed a model's context window.
    """
    return [s.position for s in segments if len(s.text) > max_zeichen]
