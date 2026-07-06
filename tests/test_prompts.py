"""Tests for kodiak.prompts (system/user prompt building + version hashing)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kodiak import prompts
from kodiak.config import Codebuch, load_codebuch

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def codebuch() -> Codebuch:
    return load_codebuch(EXAMPLES / "beispiel_codebuch.yaml")


# --------------------------------------------------------------------------- #
# System prompt
# --------------------------------------------------------------------------- #
def test_system_prompt_contains_variables_and_categories(codebuch: Codebuch) -> None:
    text = prompts.build_system_prompt(codebuch)

    # every variable name appears
    for variable in codebuch.variablen:
        assert variable.name in text

    # every category label, definition and abgrenzung appears
    for variable in codebuch.variablen:
        for kategorie in variable.kategorien:
            assert kategorie.label in text
            if kategorie.definition:
                assert kategorie.definition in text
            if kategorie.abgrenzung:
                assert kategorie.abgrenzung in text


def test_system_prompt_mentions_examples_anchor(codebuch: Codebuch) -> None:
    text = prompts.build_system_prompt(codebuch)
    # the "beispiele" anchor is rendered (positive examples exist in the fixture)
    assert "Beispiele" in text


def test_system_prompt_contains_json_keys(codebuch: Codebuch) -> None:
    text = prompts.build_system_prompt(codebuch)
    for key in ("codierungen", "variable", "wert", "belege", "begruendung"):
        assert key in text


def test_system_prompt_includes_kontext(codebuch: Codebuch) -> None:
    text = prompts.build_system_prompt(codebuch)
    assert codebuch.kontext.strip() in text


def test_system_prompt_kontext_fallback_when_empty() -> None:
    cb = Codebuch.model_validate(
        {
            "variablen": [
                {"name": "x", "typ": "nominal", "kategorien": ["a", "b"]},
            ]
        }
    )
    text = prompts.build_system_prompt(cb)
    assert "kein zusätzlicher Kontext" in text


# --------------------------------------------------------------------------- #
# Template override (M5, plan §8.9 prompt stability)
# --------------------------------------------------------------------------- #
def test_build_system_prompt_template_override(codebuch: Codebuch) -> None:
    # A paraphrased scaffold with the same three slots produces a system prompt
    # that (a) carries the paraphrase marker and (b) still fills in the codebook.
    para = prompts.SYSTEM_TEMPLATE.replace(
        "Du bist ein Codierer", "Deine Rolle: Codierer (Paraphrase)"
    )
    default = prompts.build_system_prompt(codebuch)
    overridden = prompts.build_system_prompt(codebuch, template=para)
    assert overridden != default
    assert "Paraphrase" in overridden
    # The filled-in content (codebook + JSON schema) is identical either way.
    for variable in codebuch.variablen:
        assert variable.name in overridden
    assert "codierungen" in overridden


def test_build_prompt_template_passthrough(codebuch: Codebuch) -> None:
    para = prompts.SYSTEM_TEMPLATE.replace("REGELN", "HINWEISE ZUR CODIERUNG")
    prompt = prompts.build_prompt(codebuch, "Ein Segment.", template=para)
    assert "HINWEISE ZUR CODIERUNG" in prompt.system
    assert prompt.user == prompts.build_prompt(codebuch, "Ein Segment.").user


def test_prompt_version_hash_differs_by_template(codebuch: Codebuch) -> None:
    # Same codebook, different scaffold -> different prompt-version hash (so the
    # paraphrase codings can never collide with the main coding's resume key).
    raw = "codebook: yaml"
    para = prompts.SYSTEM_TEMPLATE + "\n(zusätzlicher Hinweis)"
    h_default = prompts.prompt_version_hash(prompts.render_template_text(), raw)
    h_para = prompts.prompt_version_hash(para, raw)
    assert h_default != h_para


# --------------------------------------------------------------------------- #
# response_format
# --------------------------------------------------------------------------- #
def test_response_format() -> None:
    assert prompts.response_format() == {"type": "json_object"}


# --------------------------------------------------------------------------- #
# User prompt
# --------------------------------------------------------------------------- #
def test_user_prompt_wraps_segment_once() -> None:
    seg = "Homeoffice ist super und ich spare Pendelzeit."
    text = prompts.build_user_prompt(seg)
    assert text.count(prompts.SEGMENT_MARKER_START) == 1
    assert text.count(prompts.SEGMENT_MARKER_END) == 1
    start = text.index(prompts.SEGMENT_MARKER_START) + len(prompts.SEGMENT_MARKER_START)
    end = text.index(prompts.SEGMENT_MARKER_END)
    assert seg in text[start:end]


def test_user_prompt_extractable_segment() -> None:
    seg = "Ein Segment mit Umlauten: Bürofläche und Grüße."
    text = prompts.build_user_prompt(seg)
    extracted = text.split(prompts.SEGMENT_MARKER_START, 1)[1]
    extracted = extracted.split(prompts.SEGMENT_MARKER_END, 1)[0]
    assert extracted.strip() == seg


def test_user_prompt_without_context_omits_header() -> None:
    text = prompts.build_user_prompt("abc", titel="T", datum="2024-01-10")
    assert "DOKUMENTKONTEXT" not in text
    assert "Titel:" not in text


def test_user_prompt_with_context_includes_header() -> None:
    text = prompts.build_user_prompt(
        "abc",
        titel="Mein Titel",
        datum="2024-01-10",
        dokument_kontext=True,
        umgebung="Umgebender Text",
    )
    assert "DOKUMENTKONTEXT" in text
    assert "Mein Titel" in text
    assert "2024-01-10" in text
    assert "Umgebender Text" in text
    # segment still wrapped exactly once
    assert text.count(prompts.SEGMENT_MARKER_START) == 1


def test_user_prompt_context_without_metadata() -> None:
    # dokument_kontext=True but no title/date/umgebung -> no crash, no empty header
    text = prompts.build_user_prompt("abc", dokument_kontext=True)
    assert "DOKUMENTKONTEXT" not in text
    assert text.count(prompts.SEGMENT_MARKER_START) == 1


# --------------------------------------------------------------------------- #
# build_prompt
# --------------------------------------------------------------------------- #
def test_build_prompt_returns_pair(codebuch: Codebuch) -> None:
    p = prompts.build_prompt(codebuch, "Ein Segment.")
    assert isinstance(p, prompts.Prompt)
    assert p.system == prompts.build_system_prompt(codebuch)
    assert prompts.SEGMENT_MARKER_START in p.user


# --------------------------------------------------------------------------- #
# Versioning
# --------------------------------------------------------------------------- #
def test_render_template_text_is_skeleton() -> None:
    assert prompts.render_template_text() == prompts.SYSTEM_TEMPLATE
    # skeleton has unfilled slots
    assert "{codebuch}" in prompts.render_template_text()


def test_prompt_version_hash_is_64_hex() -> None:
    h = prompts.prompt_version_hash("template", "codebook")
    assert len(h) == 64
    assert all(c in "0123456789abcdef" for c in h)


def test_prompt_version_hash_deterministic() -> None:
    a = prompts.prompt_version_hash("tmpl", "cb-yaml")
    b = prompts.prompt_version_hash("tmpl", "cb-yaml")
    assert a == b


def test_prompt_version_hash_changes_on_one_char() -> None:
    base = prompts.prompt_version_hash("tmpl", "codebook text")
    changed = prompts.prompt_version_hash("tmpl", "codebook texu")
    assert base != changed


def test_prompt_version_hash_changes_on_template_change() -> None:
    a = prompts.prompt_version_hash("tmpl", "cb")
    b = prompts.prompt_version_hash("tmpl2", "cb")
    assert a != b


def test_prompt_version_hash_matches_known_value() -> None:
    import hashlib

    payload = "template" + "\n---\n" + "codebook"
    expected = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    assert prompts.prompt_version_hash("template", "codebook") == expected
