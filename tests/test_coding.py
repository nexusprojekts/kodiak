"""Tests for kodiak.coding (validation, MockLLM, providers, backoff, resume).

No network is performed: only the mock provider (or monkeypatched providers) is
used. Exact-value assertions are limited to deterministic pieces; the alpha
shape/range is covered by the integration test, not here.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from litellm.exceptions import APIConnectionError

from kodiak import coding
from kodiak.coding import (
    CodingProgress,
    CodingResult,
    LiteLLMProvider,
    LLMResponse,
    MockLLM,
    ProviderCallError,
    ResponseParseError,
    SchluesselFehlt,
    WorkItem,
    _code_item,
    build_worklist,
    call_with_backoff,
    make_provider,
    normalize_quote,
    parse_response,
    quote_in_segment,
    run_coding,
    validate_codierung,
)
from kodiak.config import Config, KodiakError, ModellConfig, load_codebuch
from kodiak.db import Database
from kodiak.i18n import set_language
from kodiak.prompts import build_prompt, build_user_prompt, response_format

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture(autouse=True)
def _default_language():
    """Pin the reference language (EN) so migrated-string assertions are stable
    regardless of test ordering; content-validation reasons stay German either
    way (they are not localized)."""
    set_language("en")
    yield
    set_language("en")


@pytest.fixture(scope="module")
def codebuch():
    return load_codebuch(EXAMPLES / "beispiel_codebuch.yaml")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
@dataclass
class _Seg:
    """Minimal duck-typed Segment for db.insert_segments (avoids segmenter dep)."""

    position: int
    char_start: int
    char_end: int
    text: str


def _make_config(names=("mock-a", "mock-b"), *, wiederholungen=1) -> Config:
    return Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [{"name": n, "provider": "mock"} for n in names],
            "codierung": {"wiederholungen": wiederholungen},
        }
    )


def _seed_two_segments(db: Database) -> list[int]:
    doc_id = db.insert_document(
        source_id="doc-1",
        title="Beitrag 1",
        date="2024-01-10",
        text="ganzer Dokumenttext",
        meta={"quelle": "forum"},
    )
    segs = [
        _Seg(0, 0, 45, "Homeoffice ist super. Ich bin sehr produktiv."),
        _Seg(1, 46, 95, "Homeoffice ist schlecht. Der Austausch fehlt mir."),
    ]
    return db.insert_segments(doc_id, segs)


# --------------------------------------------------------------------------- #
# Quote normalization / matching
# --------------------------------------------------------------------------- #
def test_quote_whitespace_collapse():
    assert quote_in_segment("Hallo Welt wie geht's", "Hallo   Welt\nwie   geht's")


def test_quote_char_unification_segment_typographic():
    # Segment uses typographic quotes; the quote is straight (no quote chars).
    assert quote_in_segment("Homeoffice", 'Er lobt „Homeoffice" ausdrücklich.')


def test_quote_char_unification_quote_typographic():
    # Quote uses typographic German quotes (U+201E / U+201C); segment is straight.
    typographic_quote = "„gut“"
    assert quote_in_segment(typographic_quote, 'Das ist "gut" heute.')


def test_quote_case_insensitive():
    assert quote_in_segment("HOMEOFFICE", "Homeoffice ist gut")


def test_quote_nfc_umlaut():
    quote_nfd = unicodedata.normalize("NFD", "Bürofläche")
    assert quote_in_segment(quote_nfd, "Die Bürofläche ist zu groß geworden.")


def test_quote_negative_not_present():
    assert not quote_in_segment("völliger Unsinn", "Homeoffice ist gut")


def test_quote_ellipsis_in_order():
    segment = "Ich spare zwei Stunden Pendelzeit und bin produktiver als je zuvor."
    assert quote_in_segment("Ich spare … produktiver", segment)
    assert quote_in_segment("Ich spare ... produktiver", segment)


def test_quote_ellipsis_wrong_order():
    segment = "Ich spare zwei Stunden Pendelzeit und bin produktiver als je zuvor."
    assert not quote_in_segment("produktiver … Ich spare", segment)


def test_normalize_quote_idempotent_and_casefold():
    assert normalize_quote("  Ä  B  ") == normalize_quote("ä b")


# --------------------------------------------------------------------------- #
# parse_response
# --------------------------------------------------------------------------- #
def test_parse_response_strict():
    assert parse_response('{"codierungen": []}') == {"codierungen": []}


def test_parse_response_embedded_in_prose():
    raw = 'Hier ist die Antwort:\n```json\n{"codierungen": [{"variable": "x"}]}\n```\nDanke!'
    parsed = parse_response(raw)
    assert parsed == {"codierungen": [{"variable": "x"}]}


def test_parse_response_garbage_raises():
    with pytest.raises(ResponseParseError):
        parse_response("das ist gar kein json")


def test_parse_response_unbalanced_raises():
    with pytest.raises(ResponseParseError):
        parse_response('{"codierungen": [')


# --------------------------------------------------------------------------- #
# validate_codierung
# --------------------------------------------------------------------------- #
_SEGMENT = "Homeoffice ist super. Ich bin sehr produktiv."


def _correct_parsed():
    return {
        "codierungen": [
            {
                "variable": "haltung",
                "wert": 2,
                "belege": ["Homeoffice ist super."],
                "begruendung": "Klar positive Aussage.",
            },
            {
                "variable": "fokus",
                "wert": "produktivitaet",
                "belege": ["Ich bin sehr produktiv."],
                "begruendung": "Es geht um Produktivität.",
            },
        ]
    }


def test_validate_all_valid(codebuch):
    results = validate_codierung(_correct_parsed(), codebuch, _SEGMENT)
    assert {r.variable for r in results} == {"haltung", "fokus"}
    assert all(r.valid for r in results)
    assert all(r.error is None for r in results)
    haltung = next(r for r in results if r.variable == "haltung")
    assert haltung.value == "2"  # ordinal stored as str(int)


def test_validate_value_not_allowed(codebuch):
    parsed = _correct_parsed()
    parsed["codierungen"][0]["wert"] = 5  # not in {0,1,2}
    results = validate_codierung(parsed, codebuch, _SEGMENT)
    haltung = next(r for r in results if r.variable == "haltung")
    assert not haltung.valid
    assert "nicht erlaubt" in haltung.error
    fokus = next(r for r in results if r.variable == "fokus")
    assert fokus.valid


def test_validate_hallucinated_quote(codebuch):
    parsed = _correct_parsed()
    parsed["codierungen"][0]["belege"] = ["dieser Satz kommt nirgends vor"]
    results = validate_codierung(parsed, codebuch, _SEGMENT)
    haltung = next(r for r in results if r.variable == "haltung")
    assert not haltung.valid
    assert "nicht wörtlich" in haltung.error


def test_validate_missing_variable(codebuch):
    parsed = _correct_parsed()
    parsed["codierungen"] = [parsed["codierungen"][0]]  # drop fokus
    results = validate_codierung(parsed, codebuch, _SEGMENT)
    fokus = next(r for r in results if r.variable == "fokus")
    assert not fokus.valid
    assert "Keine Codierung" in fokus.error


# --------------------------------------------------------------------------- #
# MockLLM
# --------------------------------------------------------------------------- #
def test_mockllm_produces_valid_literal_coding(codebuch):
    modell = ModellConfig(name="mock-a", provider="mock")
    mock = MockLLM(modell, codebuch)
    user = build_user_prompt(_SEGMENT)
    resp = mock.complete("system", user)
    parsed = parse_response(resp.content)
    results = validate_codierung(parsed, codebuch, _SEGMENT)
    assert all(r.valid for r in results)
    # every emitted quote is a literal substring of the segment
    for entry in parsed["codierungen"]:
        for beleg in entry["belege"]:
            assert beleg in _SEGMENT


def test_mockllm_two_coders_disagree(codebuch):
    df = pd.read_csv(EXAMPLES / "beispiel_daten.csv", dtype=str, keep_default_na=False)
    mock_a = MockLLM(ModellConfig(name="mock-a", provider="mock"), codebuch)
    mock_b = MockLLM(ModellConfig(name="mock-b", provider="mock"), codebuch)
    any_diff = False
    for text in df["text"]:
        user = build_user_prompt(text)
        wa = {c["variable"]: c["wert"] for c in parse_response(mock_a.complete("s", user).content)["codierungen"]}
        wb = {c["variable"]: c["wert"] for c in parse_response(mock_b.complete("s", user).content)["codierungen"]}
        if wa != wb:
            any_diff = True
            break
    assert any_diff, "two mock coders must disagree on at least one segment"


# --------------------------------------------------------------------------- #
# make_provider
# --------------------------------------------------------------------------- #
def test_make_provider_mock(codebuch):
    modell = ModellConfig(name="m", provider="mock")
    provider = make_provider(modell, codebuch, {})
    assert isinstance(provider, MockLLM)


def test_make_provider_missing_key(codebuch):
    modell = ModellConfig(
        name="uni", provider="openai_compatible", modell_id="x", key_env="MISSING_KEY_VAR"
    )
    with pytest.raises(SchluesselFehlt) as exc:
        make_provider(modell, codebuch, {})
    assert "MISSING_KEY_VAR" in str(exc.value)


def test_make_provider_ollama_needs_no_key(codebuch):
    modell = ModellConfig(name="lokal", provider="ollama", modell_id="mistral")
    provider = make_provider(modell, codebuch, {})
    assert isinstance(provider, LiteLLMProvider)


# --------------------------------------------------------------------------- #
# call_with_backoff
# --------------------------------------------------------------------------- #
def test_backoff_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        if calls["n"] < 3:
            raise APIConnectionError(message="down", llm_provider="openai", model="m")
        return LLMResponse(content="ok")

    result = call_with_backoff(fn, max_attempts=5)
    assert result.content == "ok"
    assert calls["n"] == 3


def test_backoff_reraises_after_max(monkeypatch):
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise APIConnectionError(message="down", llm_provider="openai", model="m")

    with pytest.raises(APIConnectionError):
        call_with_backoff(fn, max_attempts=5)
    assert calls["n"] == 5


def test_backoff_non_retryable_propagates(monkeypatch):
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise ValueError("boom")

    with pytest.raises(ValueError):
        call_with_backoff(fn)
    assert calls["n"] == 1


# --------------------------------------------------------------------------- #
# build_worklist
# --------------------------------------------------------------------------- #
def test_build_worklist_diffs_existing(tmp_path, codebuch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    coder_id = db.get_or_create_coder(type="llm", name="mock-a")
    modell = ModellConfig(name="mock-a", provider="mock")
    variablen = codebuch.variablen_namen()

    items = build_worklist(
        db,
        prompt_version_id=pv,
        coders=[(coder_id, modell)],
        variablen=variablen,
        wiederholungen=1,
        only_relevant=False,
    )
    assert len(items) == 2  # one work item per segment
    assert all(sorted(it.missing_variables) == sorted(variablen) for it in items)

    # Pre-insert one variable of the first segment -> its work item shrinks.
    run_id = db.create_run(coder_id=coder_id, prompt_version_id=pv)
    db.insert_coding(
        segment_id=seg_ids[0], coder_id=coder_id, run_id=run_id, prompt_version_id=pv,
        variable="haltung", value="2", quotes=["x"], rationale=None,
        raw_response="", valid=True, error=None, repeat_index=0,
    )
    items2 = build_worklist(
        db, prompt_version_id=pv, coders=[(coder_id, modell)],
        variablen=variablen, wiederholungen=1, only_relevant=False,
    )
    first = next(it for it in items2 if it.segment_id == seg_ids[0])
    assert first.missing_variables == ["fokus"]
    db.close()


def test_build_worklist_segment_ids_subset(tmp_path, codebuch):
    """segment_ids restricts the worklist to that subset (across coders/vars/repeats)."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    coder_a = db.get_or_create_coder(type="llm", name="mock-a")
    coder_b = db.get_or_create_coder(type="llm", name="mock-b")
    modell_a = ModellConfig(name="mock-a", provider="mock")
    modell_b = ModellConfig(name="mock-b", provider="mock")
    variablen = codebuch.variablen_namen()
    coders = [(coder_a, modell_a), (coder_b, modell_b)]

    subset = {seg_ids[0]}
    items = build_worklist(
        db, prompt_version_id=pv, coders=coders, variablen=variablen,
        wiederholungen=2, only_relevant=False, segment_ids=subset,
    )
    # only the subset segment enters the worklist, but across all coders/repeats.
    assert {it.segment_id for it in items} == subset
    # 1 segment x 2 coders x 2 repeats = 4 work items, each with every variable.
    assert len(items) == 4
    assert all(sorted(it.missing_variables) == sorted(variablen) for it in items)

    # segment_ids=None (the default) is byte-identical to omitting it: both segments.
    all_items = build_worklist(
        db, prompt_version_id=pv, coders=coders, variablen=variablen,
        wiederholungen=1, only_relevant=False, segment_ids=None,
    )
    assert {it.segment_id for it in all_items} == set(seg_ids)

    # an empty set restricts to nothing -> no work items.
    assert build_worklist(
        db, prompt_version_id=pv, coders=coders, variablen=variablen,
        wiederholungen=1, only_relevant=False, segment_ids=set(),
    ) == []
    db.close()


# --------------------------------------------------------------------------- #
# run_coding — resume semantics (mandatory)
# --------------------------------------------------------------------------- #
def _count_codings(db: Database, pv: int) -> int:
    return len(list(db.iter_codings(prompt_version_id=pv)))


def _coded_segment_ids(db: Database, pv: int) -> set[int]:
    return {int(r["segment_id"]) for r in db.iter_codings(prompt_version_id=pv)}


def test_run_coding_full_then_resume(tmp_path, codebuch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a", "mock-b"))

    # Full run: 2 segments x 2 coders x 2 variables = 8 codings, all valid.
    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert _count_codings(db, pv) == 8
    assert all(int(r["valid"]) == 1 for r in db.iter_codings(prompt_version_id=pv))
    assert sum(s["n_ok"] for s in stats.values()) == 8

    # Re-run: idempotent, zero new rows.
    stats2 = run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert _count_codings(db, pv) == 8
    assert sum(s["n_ok"] + s["n_invalid"] for s in stats2.values()) == 0

    # Delete two rows (simulate a crash / partial gap), re-run refills exactly them.
    rows = list(db.iter_codings(prompt_version_id=pv))
    gap_ids = [int(rows[0]["id"]), int(rows[3]["id"])]
    placeholders = ",".join("?" for _ in gap_ids)
    db._conn.execute(f"DELETE FROM codings WHERE id IN ({placeholders})", gap_ids)
    db._conn.commit()
    assert _count_codings(db, pv) == 6

    stats3 = run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert _count_codings(db, pv) == 8  # back to full, no duplicates
    assert sum(s["n_ok"] + s["n_invalid"] for s in stats3.values()) == 2
    db.close()


def test_run_coding_segment_ids_codes_only_subset(tmp_path, codebuch):
    """run_coding(segment_ids=...) codes exactly the subset, nothing else."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a", "mock-b"))

    subset = {seg_ids[0]}
    stats = run_coding(
        db, config, codebuch, prompt_version_id=pv, env={}, segment_ids=subset
    )
    # 1 segment x 2 coders x 2 variables = 4 codings, all on the subset segment.
    assert _count_codings(db, pv) == 4
    assert _coded_segment_ids(db, pv) == subset
    assert all(int(r["valid"]) == 1 for r in db.iter_codings(prompt_version_id=pv))
    assert sum(s["n_ok"] for s in stats.values()) == 4
    assert sum(s["n_invalid"] for s in stats.values()) == 0
    db.close()


def test_run_coding_segment_ids_resume_fills_complement(tmp_path, codebuch):
    """Pilot on a subset, then an unrestricted run fills exactly the complement
    under the same prompt_version and re-codes nothing already done."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a", "mock-b"))

    subset = {seg_ids[0]}
    complement = {seg_ids[1]}

    # First: pilot on the subset only.
    stats1 = run_coding(
        db, config, codebuch, prompt_version_id=pv, env={}, segment_ids=subset
    )
    assert _count_codings(db, pv) == 4
    assert _coded_segment_ids(db, pv) == subset
    assert sum(s["n_ok"] for s in stats1.values()) == 4

    # Then: unrestricted run under the SAME pv -> fills exactly the complement,
    # re-codes nothing already coded (resume via the UNIQUE constraint).
    stats2 = run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert _count_codings(db, pv) == 8  # both segments now fully coded
    assert _coded_segment_ids(db, pv) == set(seg_ids)
    # exactly the complement (1 segment x 2 coders x 2 variables = 4) was new work;
    # the subset was skipped, not re-coded (else this would be 8).
    assert sum(s["n_ok"] for s in stats2.values()) == 4
    assert sum(s["n_invalid"] for s in stats2.values()) == 0

    # per-segment coding counts: each segment has 2 coders x 2 variables = 4.
    per_segment: dict[int, int] = {}
    for r in db.iter_codings(prompt_version_id=pv):
        per_segment[int(r["segment_id"])] = per_segment.get(int(r["segment_id"]), 0) + 1
    assert per_segment[seg_ids[0]] == 4
    assert per_segment[seg_ids[1]] == 4
    assert set(per_segment) == subset | complement

    # A third unrestricted run is a no-op (everything is already coded).
    stats3 = run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert _count_codings(db, pv) == 8
    assert sum(s["n_ok"] + s["n_invalid"] for s in stats3.values()) == 0
    db.close()


def test_run_coding_preserves_existing_partial(tmp_path, codebuch):
    """A pre-existing (partial) coding is never overwritten by INSERT OR IGNORE."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a", "mock-b"))

    coder_a = db.get_or_create_coder(type="llm", name="mock-a")
    run_id = db.create_run(coder_id=coder_a, prompt_version_id=pv)
    db.insert_coding(
        segment_id=seg_ids[0], coder_id=coder_a, run_id=run_id, prompt_version_id=pv,
        variable="haltung", value="0", quotes=["marker"], rationale=None,
        raw_response="PRE_EXISTING", valid=True, error=None, repeat_index=0,
    )

    run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert _count_codings(db, pv) == 8

    row = db._conn.execute(
        "SELECT value, raw_response FROM codings "
        "WHERE segment_id=? AND coder_id=? AND variable='haltung' AND repeat_index=0",
        (seg_ids[0], coder_a),
    ).fetchone()
    assert row["raw_response"] == "PRE_EXISTING"  # untouched: only the gap was filled
    assert row["value"] == "0"
    db.close()


def test_run_coding_progress_callback(tmp_path, codebuch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a",))
    seen: list[CodingProgress] = []
    run_coding(db, config, codebuch, prompt_version_id=pv, env={}, progress=seen.append)
    assert seen
    last = seen[-1]
    assert last.total == 4  # 2 segments x 2 variables for one coder
    assert last.done == last.ok + last.invalid
    db.close()


def test_run_coding_force_mock_bypasses_network(tmp_path, codebuch):
    """force_mock turns a non-mock config into mock coders without any key."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [
                {"name": "uni", "provider": "openai_compatible", "modell_id": "x",
                 "key_env": "MISSING_KEY_VAR"},
            ],
        }
    )
    run_coding(db, config, codebuch, prompt_version_id=pv, env={}, force_mock=True)
    assert _count_codings(db, pv) == 4  # 2 segments x 2 variables
    assert all(int(r["valid"]) == 1 for r in db.iter_codings(prompt_version_id=pv))
    db.close()


# --------------------------------------------------------------------------- #
# Cost limit
# --------------------------------------------------------------------------- #
class _CostProvider:
    """A provider that returns valid mock codings but reports non-zero tokens."""

    def __init__(self, codebuch):
        self._mock = MockLLM(SimpleNamespace(name="cost"), codebuch)

    def complete(self, system, user, *, response_format=None):
        r = self._mock.complete(system, user)
        return LLMResponse(content=r.content, tokens_prompt=1000, tokens_completion=1000)


def test_run_coding_cost_limit_stops(tmp_path, codebuch, monkeypatch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    # three segments so the pool cannot code everything before the limit trips
    doc_id = db.insert_document(
        source_id="d", title=None, date=None, text="t", meta={}
    )
    db.insert_segments(
        doc_id,
        [
            _Seg(0, 0, 21, "Erstes Segment hier."),
            _Seg(1, 22, 43, "Zweites Segment hier."),
            _Seg(2, 44, 64, "Drittes Segment da."),
        ],
    )
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [
                {"name": "teuer", "provider": "openai_compatible", "modell_id": "x",
                 "max_parallel": 1, "preis_prompt_eur_pro_1k": 1.0},
            ],
            "codierung": {"kostenlimit_eur": 0.5},
        }
    )
    monkeypatch.setattr(
        coding, "make_provider", lambda modell, cb, env: _CostProvider(cb)
    )
    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={})

    # Only the first segment (one work item, 2 variables) was coded before stop.
    assert _count_codings(db, pv) == 2
    assert stats["teuer"]["kosten_eur"] >= 0.5
    status = db._conn.execute("SELECT status FROM runs").fetchone()["status"]
    assert status == "stopped"
    db.close()


class _NoUsageProvider:
    """Valid mock codings, but the provider reports NO token usage (usage=None)."""

    def __init__(self, codebuch):
        self._mock = MockLLM(SimpleNamespace(name="nousage"), codebuch)

    def complete(self, system, user, *, response_format=None):
        r = self._mock.complete(system, user)
        return LLMResponse(content=r.content, tokens_prompt=None, tokens_completion=None)


def test_run_coding_cost_limit_stops_without_usage(tmp_path, codebuch, monkeypatch):
    """F14: a priced provider that omits token usage must still hit the cost stop.

    Without the characters/4 fallback the cost stayed 0, silently disabling the
    kostenlimit runtime stop for such providers.
    """
    db = Database(tmp_path / "p.db")
    db.init_schema()
    doc_id = db.insert_document(source_id="d", title=None, date=None, text="t", meta={})
    db.insert_segments(
        doc_id,
        [
            _Seg(0, 0, 21, "Erstes Segment hier."),
            _Seg(1, 22, 43, "Zweites Segment hier."),
            _Seg(2, 44, 64, "Drittes Segment da."),
        ],
    )
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [
                {"name": "teuer", "provider": "openai_compatible", "modell_id": "x",
                 "max_parallel": 1, "preis_prompt_eur_pro_1k": 1.0},
            ],
            "codierung": {"kostenlimit_eur": 0.01},
        }
    )
    monkeypatch.setattr(
        coding, "make_provider", lambda modell, cb, env: _NoUsageProvider(cb)
    )
    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={})

    # The estimated cost grew (so the cap could fire) and the run stopped early.
    assert stats["teuer"]["kosten_eur"] > 0
    assert _count_codings(db, pv) == 2  # only the first work item persisted
    status = db._conn.execute("SELECT status FROM runs").fetchone()["status"]
    assert status == "stopped"
    db.close()


def test_run_coding_global_budget_carry_over_across_models(tmp_path, codebuch, monkeypatch):
    """F24: once the global budget trips, later models get an empty 'stopped' run.

    ``run_coding`` accumulates cost across all models; a later model must be
    recorded as an empty stopped run WITHOUT constructing a provider.
    """
    db = Database(tmp_path / "p.db")
    db.init_schema()
    doc_id = db.insert_document(source_id="d", title=None, date=None, text="t", meta={})
    db.insert_segments(
        doc_id,
        [
            _Seg(0, 0, 21, "Erstes Segment hier."),
            _Seg(1, 22, 43, "Zweites Segment hier."),
            _Seg(2, 44, 64, "Drittes Segment da."),
        ],
    )
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [
                {"name": "teuer", "provider": "openai_compatible", "modell_id": "x",
                 "max_parallel": 1, "preis_prompt_eur_pro_1k": 1.0},
                {"name": "teuer2", "provider": "openai_compatible", "modell_id": "y",
                 "max_parallel": 1, "preis_prompt_eur_pro_1k": 1.0},
            ],
            "codierung": {"kostenlimit_eur": 0.5},
        }
    )
    calls = {"n": 0}

    def counting_make_provider(modell, cb, env):
        calls["n"] += 1
        return _CostProvider(cb)

    monkeypatch.setattr(coding, "make_provider", counting_make_provider)
    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={})

    statuses = [
        r["status"]
        for r in db._conn.execute("SELECT status FROM runs ORDER BY id").fetchall()
    ]
    assert statuses == ["stopped", "stopped"]
    assert stats["teuer2"] == {
        "n_ok": 0, "n_invalid": 0, "n_calls": 0, "tokens": 0,
        "kosten_eur": 0.0, "n_provider_fehler": 0,
    }
    assert calls["n"] == 1  # the second model builds no provider
    assert _count_codings(db, pv) == 2  # only model 1's first work item persisted
    db.close()


# --------------------------------------------------------------------------- #
# F1 — provider-level failure: no rows, run 'error', pause + refill on resume
# --------------------------------------------------------------------------- #
class _FailingProvider:
    """Provider that always fails at the network/provider level."""

    def __init__(self, exc: Exception):
        self._exc = exc
        self.calls = 0

    def complete(self, system, user, *, response_format=None):
        self.calls += 1
        raise self._exc


def _api_conn_error() -> APIConnectionError:
    return APIConnectionError(
        message="connection refused", llm_provider="openai", model="m"
    )


def _real_config(name="uni", provider="openai_compatible"):
    return Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [
                {
                    "name": name,
                    "provider": provider,
                    "modell_id": "x",
                    "key_env": "K" if provider == "openai_compatible" else None,
                }
            ],
        }
    )


def test_run_coding_provider_failure_no_rows_status_error_then_refills(
    tmp_path, codebuch, monkeypatch
):
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _real_config()

    monkeypatch.setattr(
        coding, "make_provider", lambda m, cb, env: _FailingProvider(_api_conn_error())
    )
    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={"K": "sk"})

    # Provider outage -> nothing persisted (the UNIQUE keys stay missing).
    assert _count_codings(db, pv) == 0
    statuses = [r["status"] for r in db._conn.execute("SELECT status FROM runs").fetchall()]
    assert statuses == ["error"]
    assert stats["uni"]["n_provider_fehler"] >= 1
    assert "failed" in stats["uni"]["fehler"].lower()  # EN: "LLM call failed: ..."

    # 'API is back' -> the next run refills exactly the missing keys, all valid.
    monkeypatch.setattr(coding, "make_provider", lambda m, cb, env: MockLLM(m, codebuch))
    run_coding(db, config, codebuch, prompt_version_id=pv, env={"K": "sk"})
    assert _count_codings(db, pv) == 4  # 2 segments x 2 variables
    assert all(int(r["valid"]) == 1 for r in db.iter_codings(prompt_version_id=pv))
    db.close()


def test_run_coding_provider_failure_ollama_hint(tmp_path, codebuch, monkeypatch):
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _real_config(name="lokal", provider="ollama")

    monkeypatch.setattr(
        coding, "make_provider", lambda m, cb, env: _FailingProvider(_api_conn_error())
    )
    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert "ollama serve" in stats["lokal"]["fehler"]
    assert _count_codings(db, pv) == 0
    db.close()


def test_run_coding_other_models_continue_after_one_fails(tmp_path, codebuch, monkeypatch):
    """A provider outage in one model must not stop a healthy second model."""
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [
                {"name": "kaputt", "provider": "openai_compatible", "modell_id": "x", "key_env": "K"},
                {"name": "gesund", "provider": "mock"},
            ],
        }
    )

    def provider_for(m, cb, env):
        if m.provider == "mock":
            return MockLLM(m, cb)
        return _FailingProvider(_api_conn_error())

    monkeypatch.setattr(coding, "make_provider", provider_for)
    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={"K": "sk"})

    # The failed model wrote nothing; the healthy model coded all its variables.
    assert stats["kaputt"]["n_provider_fehler"] >= 1
    assert stats["gesund"]["n_ok"] == 4
    healthy_coder = db._conn.execute(
        "SELECT id FROM coders WHERE name = 'gesund'"
    ).fetchone()["id"]
    healthy_rows = [
        r for r in db.iter_codings(prompt_version_id=pv)
        if int(r["coder_id"]) == int(healthy_coder)
    ]
    assert len(healthy_rows) == 4
    statuses = {
        r["name"]: r["status"]
        for r in db._conn.execute(
            "SELECT c.name AS name, r.status AS status "
            "FROM runs r JOIN coders c ON c.id = r.coder_id"
        ).fetchall()
    }
    assert statuses["kaputt"] == "error"
    assert statuses["gesund"] == "ok"
    db.close()


# --------------------------------------------------------------------------- #
# F4 — content-retry merges: attempt-1-valid variables survive a bad retry
# --------------------------------------------------------------------------- #
class _ScriptedProvider:
    """Returns queued raw responses in order; records the prompts it saw."""

    def __init__(self, answers):
        self._answers = list(answers)
        self.prompts: list[str] = []

    def complete(self, system, user, *, response_format=None):
        self.prompts.append(user)
        return LLMResponse(content=self._answers.pop(0))


_MERGE_SEGMENT = "Homeoffice ist super. Ich bin sehr produktiv."


def _merge_item(modell):
    return WorkItem(
        segment_id=1, segment_text=_MERGE_SEGMENT, titel=None, datum=None,
        coder_id=1, modell=modell, repeat_index=0,
        missing_variables=["haltung", "fokus"],
    )


def test_content_retry_merge_keeps_attempt1_valid(codebuch):
    # attempt 1: haltung VALID, fokus INVALID (hallucinated quote)
    resp1 = json.dumps({"codierungen": [
        {"variable": "haltung", "wert": 2,
         "belege": ["Homeoffice ist super."], "begruendung": "ok"},
        {"variable": "fokus", "wert": "produktivitaet",
         "belege": ["dieses Zitat existiert nicht"], "begruendung": "x"},
    ]})
    # attempt 2: fokus fixed, but haltung now has a wrong value + hallucinated quote
    resp2 = json.dumps({"codierungen": [
        {"variable": "haltung", "wert": 0,
         "belege": ["auch nicht im Segment"], "begruendung": "y"},
        {"variable": "fokus", "wert": "produktivitaet",
         "belege": ["Ich bin sehr produktiv."], "begruendung": "z"},
    ]})
    modell = ModellConfig(name="m", provider="openai_compatible", modell_id="x")
    prov = _ScriptedProvider([resp1, resp2])
    results, info = _code_item(
        prov, build_prompt(codebuch, _MERGE_SEGMENT), _merge_item(modell),
        codebuch, modell, response_format(),
    )
    assert info["n_calls"] == 2
    assert "Die vorherige Antwort war fehlerhaft" in prov.prompts[1]  # hint appended
    # haltung keeps its attempt-1 result (value "2"), NOT attempt-2's garbage.
    assert results["haltung"].valid
    assert results["haltung"].value == "2"
    assert results["fokus"].valid  # fixed on the retry


def test_content_retry_garbage_retry_keeps_attempt1_valid(codebuch):
    resp1 = json.dumps({"codierungen": [
        {"variable": "haltung", "wert": 2,
         "belege": ["Homeoffice ist super."], "begruendung": "ok"},
        {"variable": "fokus", "wert": "produktivitaet",
         "belege": ["gibt es nicht"], "begruendung": "x"},
    ]})
    modell = ModellConfig(name="m", provider="openai_compatible", modell_id="x")
    prov = _ScriptedProvider([resp1, "voellig kaputt {{{"])
    results, _ = _code_item(
        prov, build_prompt(codebuch, _MERGE_SEGMENT), _merge_item(modell),
        codebuch, modell, response_format(),
    )
    # An unparseable retry must not downgrade the attempt-1-valid variable.
    assert results["haltung"].valid
    assert results["haltung"].value == "2"
    assert not results["fokus"].valid
    assert "Antwort nicht lesbar" in results["fokus"].error


# --------------------------------------------------------------------------- #
# F1/_code_item — provider error is raised, not persisted
# --------------------------------------------------------------------------- #
def test_code_item_raises_provider_call_error(codebuch, monkeypatch):
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    modell = ModellConfig(name="m", provider="openai_compatible", modell_id="x")
    prov = _FailingProvider(_api_conn_error())
    with pytest.raises(ProviderCallError):
        _code_item(
            prov, build_prompt(codebuch, _MERGE_SEGMENT), _merge_item(modell),
            codebuch, modell, response_format(),
        )


# --------------------------------------------------------------------------- #
# F6 — force_mock uses a SEPARATE coder identity; real worklist unaffected
# --------------------------------------------------------------------------- #
def test_force_mock_registers_separate_coder_identity(tmp_path, codebuch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _real_config(name="gpt-real")

    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={}, force_mock=True)

    # Stats and coder row carry the mock-suffixed identity with provider 'mock'.
    assert "gpt-real (mock)" in stats
    assert "gpt-real" not in stats
    mock_coder = db._conn.execute(
        "SELECT * FROM coders WHERE name = 'gpt-real (mock)'"
    ).fetchone()
    assert mock_coder is not None
    assert mock_coder["provider"] == "mock"
    # The REAL coder identity was never created -> its worklist is untouched.
    assert db._conn.execute(
        "SELECT * FROM coders WHERE name = 'gpt-real'"
    ).fetchone() is None

    # All codings belong to the mock coder.
    rows = list(db.iter_codings(prompt_version_id=pv))
    assert len(rows) == 4
    assert all(int(r["coder_id"]) == int(mock_coder["id"]) for r in rows)

    # A subsequent real run would still have everything to do (mock rows don't
    # satisfy the real coder's resume diff).
    real_coder = db.get_or_create_coder(
        type="llm", name="gpt-real", provider="openai_compatible", model="x"
    )
    wl = build_worklist(
        db, prompt_version_id=pv, coders=[(real_coder, config.modelle[0])],
        variablen=codebuch.variablen_namen(), wiederholungen=1, only_relevant=False,
    )
    assert sum(len(it.missing_variables) for it in wl) == 4
    db.close()


def test_force_mock_keeps_name_for_configured_mock(tmp_path, codebuch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a",))

    stats = run_coding(db, config, codebuch, prompt_version_id=pv, env={}, force_mock=True)
    assert "mock-a" in stats  # provider already mock -> name unchanged
    assert db._conn.execute(
        "SELECT * FROM coders WHERE name = 'mock-a (mock)'"
    ).fetchone() is None
    db.close()


# --------------------------------------------------------------------------- #
# F11 — parse_response: preamble braces / largest balanced block
# --------------------------------------------------------------------------- #
def test_parse_response_balanced_preamble_brace():
    raw = 'Hinweis {gekuerzt}: {"codierungen": []}'
    assert parse_response(raw) == {"codierungen": []}


def test_parse_response_unbalanced_preamble_brace():
    raw = 'Ergebnis { folgt: {"codierungen": []}'
    assert parse_response(raw) == {"codierungen": []}


def test_parse_response_prefers_largest_block():
    raw = '{"a": 1} danach {"codierungen": [{"variable": "x"}]}'
    assert parse_response(raw) == {"codierungen": [{"variable": "x"}]}


# --------------------------------------------------------------------------- #
# F12 — normalize/quote: ignorable code points, ß, quote-only belege
# --------------------------------------------------------------------------- #
def test_quote_soft_hyphen_stripped():
    # Soft hyphen (U+00AD) inside the segment word; the quote has none.
    assert quote_in_segment("Bundestag", "Der Bun­destag tagt heute.")


def test_quote_zero_width_chars_stripped():
    for zw in ("​", "‌", "‍", "﻿"):
        assert quote_in_segment("Bundestag", f"Der Bundes{zw}tag tagt heute.")


def test_quote_eszett_no_false_positive():
    # lower() (not casefold) must not fold ß -> ss.
    assert not quote_in_segment("Maße", "Die Masse der Teilchen ist gering.")
    assert not quote_in_segment("in Massen", "Bier in Maßen trinken.")


def test_quote_only_beleg_rejected(codebuch):
    segment = 'Er sagte "Homeoffice ist super." Ich bin sehr produktiv.'
    parsed = {
        "codierungen": [
            {"variable": "haltung", "wert": 2, "belege": ['"'], "begruendung": "x"},
            {"variable": "fokus", "wert": "produktivitaet",
             "belege": ["Ich bin sehr produktiv."], "begruendung": "y"},
        ]
    }
    results = validate_codierung(parsed, codebuch, segment)
    haltung = next(r for r in results if r.variable == "haltung")
    assert not haltung.valid
    assert "zitierfähigen Text" in haltung.error
    # The bare quote char IS literally present (so the old code accepted it);
    # the validation layer now rejects it for lack of citable text.
    assert quote_in_segment('"', segment)
    fokus = next(r for r in results if r.variable == "fokus")
    assert fokus.valid


# --------------------------------------------------------------------------- #
# F13 — unexpected worker exception marks the run 'error' and re-raises
# --------------------------------------------------------------------------- #
def test_run_coding_worker_exception_marks_run_error(tmp_path, codebuch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a",))

    def boom(_progress):
        raise RuntimeError("boom from progress")

    with pytest.raises(RuntimeError):
        run_coding(db, config, codebuch, prompt_version_id=pv, env={}, progress=boom)

    rows = db._conn.execute("SELECT status, finished_at FROM runs").fetchall()
    assert [r["status"] for r in rows] == ["error"]
    assert all(r["finished_at"] is not None for r in rows)  # not stuck 'running'
    db.close()


# --------------------------------------------------------------------------- #
# test_connection — one-shot provider probe for the wizard/dashboard (M2)
# --------------------------------------------------------------------------- #
def test_connection_mock_no_network():
    ok, detail = coding.test_connection(
        ModellConfig(name="m", provider="mock"), env={}
    )
    assert (ok, detail) == (True, "mock")


def test_connection_missing_key_no_raise():
    modell = ModellConfig(
        name="uni", provider="openai_compatible", modell_id="x", key_env="MISSING_KEY_VAR"
    )
    # never raises; reports failure with the missing env-var name in the message.
    ok, detail = coding.test_connection(modell, env={})
    assert ok is False
    assert "MISSING_KEY_VAR" in detail


def test_connection_success_returns_reply(monkeypatch):
    modell = ModellConfig(
        name="uni", provider="openai_compatible", modell_id="x", key_env="K"
    )
    monkeypatch.setattr(
        LiteLLMProvider,
        "complete",
        lambda self, system, user, *, response_format=None: LLMResponse(content="  OK  "),
    )
    ok, detail = coding.test_connection(modell, env={"K": "sk"})
    assert ok is True
    assert detail == "OK"  # stripped


def test_connection_success_truncates_reply(monkeypatch):
    modell = ModellConfig(name="lokal", provider="ollama", modell_id="mistral")
    monkeypatch.setattr(
        LiteLLMProvider,
        "complete",
        lambda self, system, user, *, response_format=None: LLMResponse(content="A" * 250),
    )
    ok, detail = coding.test_connection(modell, env={})
    assert ok is True
    assert len(detail) == 100


def test_connection_failure_ollama_hint(monkeypatch):
    modell = ModellConfig(name="lokal", provider="ollama", modell_id="mistral")

    def boom(self, system, user, *, response_format=None):
        raise _api_conn_error()

    monkeypatch.setattr(LiteLLMProvider, "complete", boom)
    ok, detail = coding.test_connection(modell, env={})
    assert ok is False
    assert "ollama serve" in detail
    assert "Ollama" in detail  # EN reference hint


def test_connection_failure_generic(monkeypatch):
    # openai_compatible provider: even an APIConnectionError yields the generic
    # message (the Ollama hint is gated on provider == 'ollama').
    modell = ModellConfig(
        name="uni", provider="openai_compatible", modell_id="x", key_env="K"
    )

    def boom(self, system, user, *, response_format=None):
        raise _api_conn_error()

    monkeypatch.setattr(LiteLLMProvider, "complete", boom)
    ok, detail = coding.test_connection(modell, env={"K": "sk"})
    assert ok is False
    assert "LLM call failed" in detail  # EN generic text
    assert "Ollama" not in detail


# --------------------------------------------------------------------------- #
# M4 — seed + drop_params in the LiteLLM completion kwargs
# --------------------------------------------------------------------------- #
def _capture_litellm(monkeypatch) -> dict:
    """Monkeypatch ``litellm.completion`` to record and return the kwargs seen."""
    captured: dict = {}

    def fake_completion(**kwargs):
        captured.update(kwargs)
        message = SimpleNamespace(content='{"codierungen": []}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)

    monkeypatch.setattr(coding.litellm, "completion", fake_completion)
    return captured


def test_complete_sets_seed_and_drop_params(monkeypatch):
    captured = _capture_litellm(monkeypatch)
    modell = ModellConfig(name="uni", provider="openai_compatible", modell_id="x")
    LiteLLMProvider(modell, api_key="sk").complete("sys", "usr")
    assert captured["seed"] == 42  # ModellConfig default seed
    assert captured["drop_params"] is True


def test_complete_seed_none_omits_seed_keeps_drop_params(monkeypatch):
    captured = _capture_litellm(monkeypatch)
    modell = ModellConfig(
        name="uni", provider="openai_compatible", modell_id="x", seed=None
    )
    LiteLLMProvider(modell, api_key="sk").complete("sys", "usr")
    assert "seed" not in captured  # None disables the seed kwarg entirely
    assert captured["drop_params"] is True  # always set, regardless of seed


def test_coder_params_includes_seed():
    assert coding._coder_params(
        ModellConfig(name="m", provider="mock", seed=7)
    )["seed"] == 7
    assert coding._coder_params(
        ModellConfig(name="m", provider="mock", seed=None)
    )["seed"] is None


# --------------------------------------------------------------------------- #
# M4 — query_ollama_metadata (mocked requests; never touches the network)
# --------------------------------------------------------------------------- #
class _FakeResp:
    """Minimal stand-in for a ``requests.Response`` (raise_for_status + json)."""

    def __init__(self, payload, *, ok=True):
        self._payload = payload
        self._ok = ok

    def raise_for_status(self):
        if not self._ok:
            raise RuntimeError("HTTP error")

    def json(self):
        return self._payload


def test_query_ollama_metadata_success_latest_match(monkeypatch):
    """digest via /api/tags (matching ``mistral`` against ``mistral:latest``) and
    quantization via /api/show."""
    def fake_get(url, timeout=None):
        assert url == "http://localhost:11434/api/tags"
        return _FakeResp({"models": [{"name": "mistral:latest", "digest": "sha256:abc"}]})

    def fake_post(url, json=None, timeout=None):
        assert url == "http://localhost:11434/api/show"
        assert json == {"model": "mistral"}
        return _FakeResp({"details": {"quantization_level": "Q4_K_M"}})

    monkeypatch.setattr(coding.requests, "get", fake_get)
    monkeypatch.setattr(coding.requests, "post", fake_post)
    modell = ModellConfig(name="lokal", provider="ollama", modell_id="mistral")
    assert coding.query_ollama_metadata(modell) == {
        "ollama_digest": "sha256:abc",
        "ollama_quantisierung": "Q4_K_M",
    }


def test_query_ollama_metadata_network_failure_both_none(monkeypatch):
    def boom(*args, **kwargs):
        raise ConnectionError("connection refused")

    monkeypatch.setattr(coding.requests, "get", boom)
    monkeypatch.setattr(coding.requests, "post", boom)
    modell = ModellConfig(name="lokal", provider="ollama", modell_id="mistral")
    assert coding.query_ollama_metadata(modell) == {
        "ollama_digest": None,
        "ollama_quantisierung": None,
    }


def test_query_ollama_metadata_strips_trailing_v1(monkeypatch):
    """A base_url ending in /v1 (OpenAI-compatible) resolves to the native root."""
    seen: dict[str, str] = {}

    def fake_get(url, timeout=None):
        seen["get"] = url
        return _FakeResp({"models": [{"name": "llama3", "digest": "d1"}]})

    def fake_post(url, json=None, timeout=None):
        seen["post"] = url
        return _FakeResp({"details": {"quantization_level": "Q8_0"}})

    monkeypatch.setattr(coding.requests, "get", fake_get)
    monkeypatch.setattr(coding.requests, "post", fake_post)
    modell = ModellConfig(
        name="lokal", provider="ollama", modell_id="llama3",
        base_url="http://host:1234/v1",
    )
    meta = coding.query_ollama_metadata(modell)
    assert seen == {
        "get": "http://host:1234/api/tags",
        "post": "http://host:1234/api/show",
    }
    assert meta == {"ollama_digest": "d1", "ollama_quantisierung": "Q8_0"}


def test_query_ollama_metadata_show_failure_keeps_digest(monkeypatch):
    """A failing /api/show leaves quantization None but preserves the digest."""
    def fake_get(url, timeout=None):
        return _FakeResp({"models": [{"name": "mistral", "digest": "sha256:keep"}]})

    def fake_post(url, json=None, timeout=None):
        raise RuntimeError("show endpoint down")

    monkeypatch.setattr(coding.requests, "get", fake_get)
    monkeypatch.setattr(coding.requests, "post", fake_post)
    modell = ModellConfig(name="lokal", provider="ollama", modell_id="mistral")
    assert coding.query_ollama_metadata(modell) == {
        "ollama_digest": "sha256:keep",
        "ollama_quantisierung": None,
    }


def test_run_coding_ollama_metadata_in_coder_params(tmp_path, codebuch, monkeypatch):
    """An ollama run stores digest/quantization in coders.params_json at start."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [{"name": "lokal", "provider": "ollama", "modell_id": "mistral"}],
        }
    )
    monkeypatch.setattr(
        coding, "query_ollama_metadata",
        lambda m, **kw: {"ollama_digest": "sha256:xyz", "ollama_quantisierung": "Q4_0"},
    )
    # ollama has no MockLLM path; swap the provider so no network is touched.
    monkeypatch.setattr(coding, "make_provider", lambda m, cb, env: MockLLM(m, cb))
    run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    params = json.loads(
        db._conn.execute("SELECT params_json FROM coders WHERE name='lokal'").fetchone()[
            "params_json"
        ]
    )
    assert params["ollama_digest"] == "sha256:xyz"
    assert params["ollama_quantisierung"] == "Q4_0"
    assert params["seed"] == 42  # seed also recorded on the coder row
    db.close()


# --------------------------------------------------------------------------- #
# M4 — relevance gating in run_coding
# --------------------------------------------------------------------------- #
def _filter_config(names=("mock-a", "mock-b")) -> Config:
    return Config.model_validate(
        {
            "projekt": {"name": "test"},
            "import": {"importer": "generic_csv"},
            "modelle": [{"name": n, "provider": "mock"} for n in names],
            "relevanzfilter": {"aktiv": True},
        }
    )


def test_run_coding_filter_ausstehend_raises(tmp_path, codebuch):
    """Filter active but segments still undecided -> localized guard, no coding."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)  # both segments relevant IS NULL (undecided)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    with pytest.raises(KodiakError) as exc:
        run_coding(db, _filter_config(), codebuch, prompt_version_id=pv, env={})
    assert "2" in str(exc.value)  # n=2 undecided in the message
    assert "undecided" in str(exc.value)  # EN localized text
    assert _count_codings(db, pv) == 0
    db.close()


def test_run_coding_filter_ausstehend_guards_even_with_segment_ids(tmp_path, codebuch):
    """The guard fires even when a pilot subset is passed (samples are post-filter)."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    with pytest.raises(KodiakError):
        run_coding(
            db, _filter_config(), codebuch, prompt_version_id=pv, env={},
            segment_ids={seg_ids[0]},
        )
    db.close()


def test_run_coding_keine_relevanten_raises(tmp_path, codebuch):
    """Filter discarded every segment -> keine_relevanten guard."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    for sid in seg_ids:
        db.set_relevance(segment_id=sid, relevant=False, source="schlagwort")
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    with pytest.raises(KodiakError) as exc:
        run_coding(db, _filter_config(), codebuch, prompt_version_id=pv, env={})
    assert "discarded every segment" in str(exc.value)  # EN localized text
    assert _count_codings(db, pv) == 0
    db.close()


def test_run_coding_filter_codes_only_relevant(tmp_path, codebuch):
    """With the filter active only relevant=1 segments are coded (mixed corpus)."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    seg_ids = _seed_two_segments(db)
    db.set_relevance(segment_id=seg_ids[0], relevant=True, source="schlagwort")
    db.set_relevance(segment_id=seg_ids[1], relevant=False, source="schlagwort")
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    run_coding(db, _filter_config(("mock-a", "mock-b")), codebuch,
               prompt_version_id=pv, env={})
    # only the relevant segment: 1 seg x 2 coders x 2 variables = 4 codings.
    assert _count_codings(db, pv) == 4
    assert _coded_segment_ids(db, pv) == {seg_ids[0]}
    db.close()


def test_run_coding_filter_inactive_codes_null_relevance(tmp_path, codebuch):
    """Filter off: NULL-relevance segments are still coded (unchanged M1 behavior)."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)  # relevant IS NULL for both
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a", "mock-b"))  # relevanzfilter inactive by default
    run_coding(db, config, codebuch, prompt_version_id=pv, env={})
    assert _count_codings(db, pv) == 8  # both undecided segments coded anyway
    db.close()


# --------------------------------------------------------------------------- #
# M4 — JSONL run log (log_dir)
# --------------------------------------------------------------------------- #
def test_run_coding_writes_jsonl_run_log(tmp_path, codebuch):
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _make_config(("mock-a",))  # one coder -> one run file
    log_dir = tmp_path / "log"
    run_coding(db, config, codebuch, prompt_version_id=pv, env={}, log_dir=log_dir)

    files = sorted(log_dir.glob("lauf_*.jsonl"))
    assert len(files) == 1  # one run per coder
    lines = [json.loads(l) for l in files[0].read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2  # 2 segments x 1 repeat, one line per completed call
    variablen = codebuch.variablen_namen()
    for rec in lines:
        assert set(rec) == {
            "segment_id", "repeat_index", "zeit",
            "raw_response", "valide_variablen", "invalide_variablen",
        }
        assert rec["repeat_index"] == 0
        assert sorted(rec["valide_variablen"]) == sorted(variablen)  # mock is valid
        assert rec["invalide_variablen"] == []
        assert rec["raw_response"]  # non-empty raw model response recorded
    db.close()


def test_run_coding_jsonl_log_provider_error_shape(tmp_path, codebuch, monkeypatch):
    monkeypatch.setattr(coding.time, "sleep", lambda s: None)
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    config = _real_config()
    monkeypatch.setattr(
        coding, "make_provider", lambda m, cb, env: _FailingProvider(_api_conn_error())
    )
    log_dir = tmp_path / "log"
    run_coding(
        db, config, codebuch, prompt_version_id=pv, env={"K": "sk"}, log_dir=log_dir
    )
    files = sorted(log_dir.glob("lauf_*.jsonl"))
    assert len(files) == 1
    lines = [json.loads(l) for l in files[0].read_text(encoding="utf-8").splitlines()]
    assert lines  # provider-error calls are logged
    for rec in lines:
        assert set(rec) == {"segment_id", "repeat_index", "zeit", "fehler"}
        assert "failed" in rec["fehler"].lower()  # EN: "LLM call failed: ..."
    db.close()


def test_run_coding_no_log_when_log_dir_none(tmp_path, codebuch):
    """Default (log_dir=None): no log directory is created."""
    db = Database(tmp_path / "p.db")
    db.init_schema()
    _seed_two_segments(db)
    pv = db.get_or_create_prompt_version(hash="h", template_text="t", codebook_yaml="c")
    run_coding(db, _make_config(("mock-a",)), codebuch, prompt_version_id=pv, env={})
    assert not (tmp_path / "log").exists()
    db.close()
