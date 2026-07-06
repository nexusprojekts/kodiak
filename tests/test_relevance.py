"""Tests for kodiak.relevance — the two-stage relevance filter.

No network is performed: only :class:`MockRelevanceLLM` or small fake provider
objects (injected by monkeypatching :func:`relevance.make_filter_provider`) are
used. Content-validation reasons are German and not localized; user-facing
error messages are asserted through the i18n catalog (pinned to EN).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from kodiak import relevance
from kodiak.coding import LLMResponse, quote_in_segment
from kodiak.config import Config, KodiakError, KonfigurationsFehler, load_codebuch
from kodiak.db import Database
from kodiak.i18n import set_language, t
from kodiak.prompts import SEGMENT_MARKER_END, SEGMENT_MARKER_START
from kodiak.relevance import (
    FilterProgress,
    FilterResult,
    MockRelevanceLLM,
    keyword_match,
    run_relevance_filter,
    validate_filter_config,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture(autouse=True)
def _default_language():
    """Pin EN so error-message assertions are order-independent."""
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
    """Minimal duck-typed Segment for db.insert_segments."""

    position: int
    char_start: int
    char_end: int
    text: str


def _seed(db: Database, texts: list[str], *, date: str = "2024-01-01") -> list[int]:
    doc_id = db.insert_document(
        source_id="doc-1", title="T", date=date, text=" ".join(texts), meta={}
    )
    segs = []
    pos = 0
    for i, txt in enumerate(texts):
        segs.append(_Seg(i, pos, pos + len(txt), txt))
        pos += len(txt) + 1
    return db.insert_segments(doc_id, segs)


def _wrap(segment_text: str) -> str:
    return f"{SEGMENT_MARKER_START}\n{segment_text}\n{SEGMENT_MARKER_END}"


def _seg_text(user: str) -> str:
    start = user.index(SEGMENT_MARKER_START) + len(SEGMENT_MARKER_START)
    end = user.index(SEGMENT_MARKER_END)
    return user[start:end].strip("\n")


def _filter_config(
    methode: str | None,
    *,
    aktiv: bool = True,
    schlagwoerter: tuple[str, ...] = (),
    modell: str | None = "filter",
    model_provider: str = "mock",
    key_env: str | None = None,
) -> Config:
    modelle = []
    if modell is not None:
        modelle = [
            {
                "name": modell,
                "provider": model_provider,
                "modell_id": None if model_provider == "mock" else "x",
                "key_env": key_env,
            }
        ]
    data: dict = {
        "projekt": {"name": "t"},
        "modelle": modelle,
        "relevanzfilter": {
            "aktiv": aktiv,
            "methode": methode,
            "schlagwoerter": list(schlagwoerter),
            "modell": modell,
        },
    }
    return Config.model_validate(data)


class _CountingProvider:
    """Counts complete() calls; returns a fixed (valid) verdict per call."""

    def __init__(self, relevant: bool = True):
        self.calls = 0
        self.relevant = relevant

    def complete(self, system, user, *, response_format=None):
        self.calls += 1
        seg = _seg_text(user)
        if self.relevant:
            return LLMResponse(content=json.dumps({"relevant": True, "beleg": seg}))
        return LLMResponse(content=json.dumps({"relevant": False, "beleg": ""}))


class _GarbageProvider:
    """Always returns an unparseable answer (drives the fail-open path)."""

    def __init__(self):
        self.calls = 0

    def complete(self, system, user, *, response_format=None):
        self.calls += 1
        return LLMResponse(content="das ist kein json")


class _FailingProvider:
    """Raises a non-retryable provider error on every call (drives the abort path)."""

    def __init__(self):
        self.calls = 0

    def complete(self, system, user, *, response_format=None):
        self.calls += 1
        raise RuntimeError("provider down")


def _use_provider(monkeypatch, provider) -> None:
    monkeypatch.setattr(
        relevance, "make_filter_provider", lambda *a, **k: provider
    )


def _new_db(tmp_path) -> Database:
    db = Database(tmp_path / "p.db")
    db.init_schema()
    return db


# --------------------------------------------------------------------------- #
# keyword_match
# --------------------------------------------------------------------------- #
def test_keyword_match_case_insensitive():
    assert keyword_match("Klimapolitik ist zentral", ["klima"])
    assert keyword_match("klima jetzt", ["KLIMA"])


def test_keyword_match_whitespace_collapse():
    # runs of whitespace on both sides are collapsed before matching
    assert keyword_match("mehr   Klima\tschutz\nbitte", ["klima schutz"])
    assert keyword_match("a b  c", ["a b c"])


def test_keyword_match_umlauts():
    assert keyword_match("Die GRÜNEN regieren", ["grünen"])
    assert keyword_match("Über allem", ["über"])


def test_keyword_match_any_of_many():
    assert keyword_match("nur wetter hier", ["klima", "wetter", "energie"])


def test_keyword_match_miss():
    assert not keyword_match("nichts davon", ["klima", "energie"])


def test_keyword_match_empty_keyword_never_matches():
    # a keyword that normalizes to "" must not match everything
    assert not keyword_match("irgendein text", ["   "])


# --------------------------------------------------------------------------- #
# validate_filter_config — full error matrix
# --------------------------------------------------------------------------- #
def test_validate_not_active():
    config = Config.model_validate({"projekt": {"name": "t"}})  # aktiv defaults False
    with pytest.raises(KonfigurationsFehler) as ei:
        validate_filter_config(config)
    assert str(ei.value) == t("error.filter.nicht_aktiv")


def test_validate_methode_missing():
    config = _filter_config(None, modell=None)
    with pytest.raises(KonfigurationsFehler) as ei:
        validate_filter_config(config)
    assert str(ei.value) == t("error.filter.methode_fehlt")


def test_validate_schlagwoerter_missing_schlagwoerter():
    config = _filter_config("schlagwoerter", schlagwoerter=(), modell=None)
    with pytest.raises(KonfigurationsFehler) as ei:
        validate_filter_config(config)
    assert str(ei.value) == t("error.filter.schlagwoerter_fehlen", methode="schlagwoerter")


def test_validate_schlagwoerter_missing_for_beides():
    config = _filter_config("beides", schlagwoerter=())
    with pytest.raises(KonfigurationsFehler) as ei:
        validate_filter_config(config)
    assert str(ei.value) == t("error.filter.schlagwoerter_fehlen", methode="beides")


def test_validate_modell_missing_for_llm():
    config = _filter_config("llm", modell=None)
    with pytest.raises(KonfigurationsFehler) as ei:
        validate_filter_config(config)
    assert str(ei.value) == t("error.filter.modell_fehlt", methode="llm")


def test_validate_modell_missing_for_beides():
    # keywords present, but no model configured
    config = _filter_config("beides", schlagwoerter=("klima",), modell=None)
    with pytest.raises(KonfigurationsFehler) as ei:
        validate_filter_config(config)
    assert str(ei.value) == t("error.filter.modell_fehlt", methode="beides")


def test_validate_modell_unknown():
    config = Config.model_validate(
        {
            "projekt": {"name": "t"},
            "modelle": [],
            "relevanzfilter": {"aktiv": True, "methode": "llm", "modell": "ghost"},
        }
    )
    with pytest.raises(KonfigurationsFehler) as ei:
        validate_filter_config(config)
    assert str(ei.value) == t("error.filter.modell_unbekannt", name="ghost")


def test_validate_model_may_be_inactive():
    # the referenced filter model may be aktiv=False — filter use is independent.
    config = Config.model_validate(
        {
            "projekt": {"name": "t"},
            "modelle": [{"name": "filter", "provider": "mock", "aktiv": False}],
            "relevanzfilter": {"aktiv": True, "methode": "llm", "modell": "filter"},
        }
    )
    validate_filter_config(config)  # must not raise


def test_validate_ok():
    config = _filter_config("beides", schlagwoerter=("klima",))
    validate_filter_config(config)  # must not raise


# --------------------------------------------------------------------------- #
# MockRelevanceLLM — determinism + literal beleg
# --------------------------------------------------------------------------- #
def test_mock_relevance_determinism_and_beleg():
    mock = MockRelevanceLLM()
    relevant_seg = "Homeoffice ist super. Ich bin sehr produktiv."
    irrelevant_seg = "zzz yyy xxx"
    for seg in (relevant_seg, irrelevant_seg):
        user = _wrap(seg)
        c1 = mock.complete("s", user).content
        c2 = mock.complete("s", user).content
        assert c1 == c2  # same input -> same verdict
        parsed = json.loads(c1)
        expected = int(hashlib.sha256(seg.encode()).hexdigest(), 16) % 10 < 7
        assert parsed["relevant"] is expected
    # the relevant case carries a literal-substring beleg
    parsed = json.loads(mock.complete("s", _wrap(relevant_seg)).content)
    assert parsed["relevant"] is True
    assert quote_in_segment(parsed["beleg"], relevant_seg)


# --------------------------------------------------------------------------- #
# run_relevance_filter — empty corpus / empty worklist
# --------------------------------------------------------------------------- #
def test_run_empty_corpus_raises(tmp_path, codebuch):
    db = _new_db(tmp_path)
    config = _filter_config("schlagwoerter", schlagwoerter=("klima",), modell=None)
    with pytest.raises(KodiakError) as ei:
        run_relevance_filter(db, config, codebuch, env={})
    assert str(ei.value) == t("error.filter.keine_segmente")
    db.close()


def test_run_empty_worklist_returns_uebersprungen(tmp_path, codebuch):
    db = _new_db(tmp_path)
    _seed(db, ["Klimapolitik zaehlt.", "Nur Wetter hier.", "Mehr Klimaschutz jetzt."])
    config = _filter_config("schlagwoerter", schlagwoerter=("klima",), modell=None)
    run_relevance_filter(db, config, codebuch, env={})  # decides all three

    # a second run finds nothing open -> only uebersprungen, nothing re-decided
    result = run_relevance_filter(db, config, codebuch, env={})
    assert result == FilterResult(
        n_geprueft=0, n_relevant=0, n_irrelevant=0, n_fehler=0, n_uebersprungen=3
    )
    db.close()


# --------------------------------------------------------------------------- #
# methode semantics
# --------------------------------------------------------------------------- #
def test_methode_schlagwoerter_no_llm(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    s1, s2, s3 = _seed(
        db, ["Klimapolitik zaehlt.", "Nur Wetter hier.", "Mehr Klimaschutz jetzt."]
    )
    config = _filter_config("schlagwoerter", schlagwoerter=("klima",), modell=None)

    # if the LLM stage were reached, this factory would blow up
    def _boom(*a, **k):
        raise AssertionError("keyword-only method must not build an LLM provider")

    monkeypatch.setattr(relevance, "make_filter_provider", _boom)

    result = run_relevance_filter(db, config, codebuch, env={})
    assert (result.n_relevant, result.n_irrelevant, result.n_geprueft) == (2, 1, 3)
    assert db.get_segment(s1)["relevant"] == 1
    assert db.get_segment(s1)["relevance_source"] == "schlagwort"
    assert db.get_segment(s2)["relevant"] == 0
    assert db.get_segment(s2)["relevance_source"] == "schlagwort"
    assert db.get_segment(s3)["relevant"] == 1
    db.close()


def test_methode_llm_calls_every_segment(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    ids = _seed(db, ["Segment eins.", "Segment zwei.", "Segment drei."])
    config = _filter_config("llm", model_provider="mock")
    prov = _CountingProvider(relevant=True)
    _use_provider(monkeypatch, prov)

    result = run_relevance_filter(db, config, codebuch, env={})
    assert prov.calls == 3  # every segment hit the LLM
    assert result.n_relevant == 3 and result.n_irrelevant == 0
    for sid in ids:
        assert db.get_segment(sid)["relevance_source"] == "llm"
    db.close()


def test_methode_beides_skips_llm_on_keyword_miss(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    s1, s2, s3 = _seed(
        db,
        ["Klimapolitik ist zentral.", "Das Wetter ist schoen.", "Mehr Klimaschutz."],
    )
    config = _filter_config("beides", schlagwoerter=("klima",))
    prov = _CountingProvider(relevant=True)
    _use_provider(monkeypatch, prov)

    result = run_relevance_filter(db, config, codebuch, env={})
    # only the two keyword hits reach the LLM; the miss is discarded directly
    assert prov.calls == 2
    assert (result.n_relevant, result.n_irrelevant) == (2, 1)
    assert db.get_segment(s1)["relevance_source"] == "llm"
    assert db.get_segment(s3)["relevance_source"] == "llm"
    assert db.get_segment(s2)["relevant"] == 0
    assert db.get_segment(s2)["relevance_source"] == "schlagwort"
    db.close()


def test_methode_beides_llm_can_discard_a_hit(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    s1, s2 = _seed(db, ["Klimapolitik hier.", "Klimaschutz dort."])
    config = _filter_config("beides", schlagwoerter=("klima",))
    prov = _CountingProvider(relevant=False)  # LLM rejects both keyword hits
    _use_provider(monkeypatch, prov)

    result = run_relevance_filter(db, config, codebuch, env={})
    assert prov.calls == 2
    assert (result.n_relevant, result.n_irrelevant) == (0, 2)
    assert db.get_segment(s1)["relevant"] == 0
    assert db.get_segment(s1)["relevance_source"] == "llm"  # decided by LLM, not keyword
    assert db.get_segment(s2)["relevance_source"] == "llm"
    db.close()


# --------------------------------------------------------------------------- #
# Fail-open after retry
# --------------------------------------------------------------------------- #
def test_fail_open_after_retry(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    ids = _seed(db, ["Eins zwei drei.", "Vier fuenf sechs."])
    config = _filter_config("llm")
    prov = _GarbageProvider()
    _use_provider(monkeypatch, prov)

    result = run_relevance_filter(db, config, codebuch, env={})
    # each segment: 1 initial call + 1 retry = 2 calls before failing open
    assert prov.calls == 4
    assert result.n_relevant == 2  # fail-open keeps the segments
    assert result.n_irrelevant == 0
    assert result.n_fehler == 2
    for sid in ids:
        row = db.get_segment(sid)
        assert row["relevant"] == 1
        assert row["relevance_source"] == "llm_fehler"
    db.close()


def test_retry_recovers_on_second_attempt(tmp_path, codebuch, monkeypatch):
    """A first invalid answer followed by a valid one is NOT counted as fehler."""
    db = _new_db(tmp_path)
    (s1,) = _seed(db, ["Ein gueltiges Segment."])
    config = _filter_config("llm")

    class _RecoverProvider:
        def __init__(self):
            self.calls = 0

        def complete(self, system, user, *, response_format=None):
            self.calls += 1
            if self.calls == 1:
                return LLMResponse(content="kaputt")
            seg = _seg_text(user)
            return LLMResponse(content=json.dumps({"relevant": True, "beleg": seg}))

    prov = _RecoverProvider()
    _use_provider(monkeypatch, prov)

    result = run_relevance_filter(db, config, codebuch, env={})
    assert prov.calls == 2  # invalid, then valid
    assert result.n_relevant == 1 and result.n_fehler == 0
    assert db.get_segment(s1)["relevance_source"] == "llm"
    db.close()


# --------------------------------------------------------------------------- #
# Resume + alle
# --------------------------------------------------------------------------- #
def test_resume_skips_already_decided(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    s1, s2, s3 = _seed(db, ["Alpha eins.", "Beta zwei.", "Gamma drei."])
    # pre-decide s1 by hand (as if a previous run stored it)
    db.set_relevance(segment_id=s1, relevant=True, source="schlagwort")

    config = _filter_config("llm")
    prov = _CountingProvider(relevant=False)
    _use_provider(monkeypatch, prov)

    result = run_relevance_filter(db, config, codebuch, env={})
    # only the two open segments were checked; the decided one was skipped
    assert prov.calls == 2
    assert result.n_uebersprungen == 1
    assert result.n_geprueft == 2
    # the pre-decided verdict is untouched
    assert db.get_segment(s1)["relevant"] == 1
    assert db.get_segment(s1)["relevance_source"] == "schlagwort"
    assert db.get_segment(s2)["relevant"] == 0
    assert db.get_segment(s3)["relevant"] == 0
    db.close()


def test_alle_resets_and_reevaluates(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    s1, s2, s3 = _seed(db, ["Alpha eins.", "Beta zwei.", "Gamma drei."])
    db.set_relevance(segment_id=s1, relevant=True, source="schlagwort")
    db.set_relevance(segment_id=s2, relevant=False, source="llm")

    config = _filter_config("llm")
    prov = _CountingProvider(relevant=True)
    _use_provider(monkeypatch, prov)

    result = run_relevance_filter(db, config, codebuch, env={}, alle=True)
    # alle resets everything first -> all three re-checked, none skipped
    assert prov.calls == 3
    assert result.n_uebersprungen == 0
    assert result.n_geprueft == 3
    assert result.n_relevant == 3
    for sid in (s1, s2, s3):
        assert db.get_segment(sid)["relevance_source"] == "llm"
    db.close()


# --------------------------------------------------------------------------- #
# force_mock
# --------------------------------------------------------------------------- #
def test_force_mock_bypasses_network_and_key(tmp_path, codebuch):
    db = _new_db(tmp_path)
    ids = _seed(db, ["Ein Segment.", "Noch eins.", "Und drei."])
    # a real provider config whose key env is unset — force_mock must ignore it
    config = _filter_config(
        "llm", model_provider="openai_compatible", key_env="MISSING_KEY_VAR"
    )
    result = run_relevance_filter(db, config, codebuch, env={}, force_mock=True)

    assert result.n_geprueft == 3
    assert result.n_fehler == 0  # the mock never produces invalid answers
    assert db.count_segments_by_relevance()["offen"] == 0
    for sid in ids:
        assert db.get_segment(sid)["relevance_source"] == "llm"
    db.close()


# --------------------------------------------------------------------------- #
# Progress callback
# --------------------------------------------------------------------------- #
def test_progress_callback(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    _seed(db, ["Klimapolitik.", "Wetterbericht.", "Klimaziel."])
    config = _filter_config("beides", schlagwoerter=("klima",))
    _use_provider(monkeypatch, _CountingProvider(relevant=True))

    seen: list[FilterProgress] = []
    run_relevance_filter(db, config, codebuch, env={}, progress=seen.append)

    assert seen  # progress was reported
    assert all(p.total == 3 for p in seen)
    assert seen[-1].done == 3  # every decided segment advanced progress
    assert [p.done for p in seen] == sorted(p.done for p in seen)  # monotonic
    db.close()


# --------------------------------------------------------------------------- #
# JSONL audit log
# --------------------------------------------------------------------------- #
def test_jsonl_log_header_and_lines(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    _seed(db, ["Klimapolitik zentral.", "Reiner Wettertext.", "Klimaschutz jetzt."])
    config = _filter_config("beides", schlagwoerter=("klima",))
    _use_provider(monkeypatch, _CountingProvider(relevant=True))

    log_dir = tmp_path / "log"
    run_relevance_filter(db, config, codebuch, env={}, log_dir=log_dir)

    files = list(log_dir.glob("filter_*.jsonl"))
    assert len(files) == 1
    lines = files[0].read_text(encoding="utf-8").splitlines()
    header = json.loads(lines[0])
    assert header["typ"] == "header"
    assert header["methode"] == "beides"
    assert header["modell"] == "filter"
    assert header["schlagwoerter"] == ["klima"]
    assert header["prompt_template"] == relevance.FILTER_SYSTEM_TEMPLATE
    assert "zeit" in header

    entries = [json.loads(x) for x in lines[1:]]
    assert len(entries) == 3
    by_source = {e["source"] for e in entries}
    assert by_source == {"llm", "schlagwort"}
    for e in entries:
        assert set(e) == {"segment_id", "relevant", "source", "beleg", "raw_response", "zeit"}
        if e["source"] == "schlagwort":
            # keyword-only verdicts carry no beleg / raw response
            assert e["beleg"] is None and e["raw_response"] is None
            assert e["relevant"] is False
        else:
            assert e["relevant"] is True
            assert e["raw_response"] is not None
    db.close()


def test_jsonl_log_records_fail_open(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    _seed(db, ["Ein Segment hier."])
    config = _filter_config("llm")
    _use_provider(monkeypatch, _GarbageProvider())

    log_dir = tmp_path / "log"
    run_relevance_filter(db, config, codebuch, env={}, log_dir=log_dir)

    entry = json.loads(
        next(log_dir.glob("filter_*.jsonl")).read_text(encoding="utf-8").splitlines()[1]
    )
    assert entry["source"] == "llm_fehler"
    assert entry["relevant"] is True
    assert entry["beleg"] is None  # fail-open has no validated quote
    assert entry["raw_response"] == "das ist kein json"  # the last raw answer is kept
    db.close()


# --------------------------------------------------------------------------- #
# Provider-error abort
# --------------------------------------------------------------------------- #
def test_provider_error_aborts_but_keeps_decided(tmp_path, codebuch, monkeypatch):
    db = _new_db(tmp_path)
    s1, s2, s3 = _seed(
        db,
        ["Klimapolitik zentral.", "Reiner Wettertext.", "Anderer Wettertext."],
    )
    # methode=beides: the two keyword misses are decided (schlagwort) BEFORE the
    # LLM stage; the single keyword hit hits the failing provider and aborts.
    config = _filter_config("beides", schlagwoerter=("klima",))
    _use_provider(monkeypatch, _FailingProvider())

    with pytest.raises(KodiakError) as ei:
        run_relevance_filter(db, config, codebuch, env={})
    assert "Provider error during relevance filtering" in str(ei.value)

    # the keyword-miss verdicts committed before the abort survive
    assert db.get_segment(s2)["relevant"] == 0
    assert db.get_segment(s2)["relevance_source"] == "schlagwort"
    assert db.get_segment(s3)["relevant"] == 0
    # the LLM segment stayed undecided (nothing persisted for it) -> resumable
    assert db.get_segment(s1)["relevant"] is None
    assert db.count_segments_by_relevance()["offen"] == 1
    db.close()


def test_provider_error_resume_after_abort(tmp_path, codebuch, monkeypatch):
    """After a provider abort, a rerun decides exactly the leftover segment."""
    db = _new_db(tmp_path)
    s1, s2 = _seed(db, ["Klimapolitik zentral.", "Reiner Wettertext."])
    config = _filter_config("beides", schlagwoerter=("klima",))

    _use_provider(monkeypatch, _FailingProvider())
    with pytest.raises(KodiakError):
        run_relevance_filter(db, config, codebuch, env={})
    assert db.get_segment(s1)["relevant"] is None  # keyword hit, LLM failed
    assert db.get_segment(s2)["relevant"] == 0  # keyword miss, decided

    # provider recovers -> rerun resumes: only s1 is still open
    prov = _CountingProvider(relevant=True)
    _use_provider(monkeypatch, prov)
    result = run_relevance_filter(db, config, codebuch, env={})
    assert prov.calls == 1  # only the leftover keyword hit
    assert result.n_uebersprungen == 1
    assert db.get_segment(s1)["relevant"] == 1
    assert db.get_segment(s1)["relevance_source"] == "llm"
    db.close()
