"""Two-stage relevance filter: keyword prefilter + cheap LLM confirmation.

The relevance filter (plan §8.3) decides, per segment, whether it belongs to the
study before the (expensive) coding stage runs. It has two stages that can be
combined via ``config.relevanzfilter.methode``:

* ``schlagwoerter`` — a keyword prefilter alone (hit -> relevant, miss ->
  discarded); no model is called.
* ``llm`` — a cheap yes/no LLM decision on every segment.
* ``beides`` — keyword prefilter first; only keyword hits are confirmed by the
  LLM (a keyword miss is discarded without any model call).

Every verdict is committed immediately (:meth:`kodiak.db.Database.set_relevance`)
so an interrupted run resumes without re-deciding stored segments. The filter is
**fail-open**: an LLM answer that stays invalid after one retry keeps the segment
(``relevant=1``, ``relevance_source='llm_fehler'``) — a false positive only costs
coding tokens, a silent false negative loses data (M4_CONTRACT §0).

The model-facing prompt (:data:`FILTER_SYSTEM_TEMPLATE`) is a German module
constant, deliberately not routed through i18n. All user-facing status/error
strings go through :func:`kodiak.i18n.t`. Identifiers/docstrings are English.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from kodiak.coding import (
    LiteLLMProvider,
    LLMResponse,
    ProviderCallError,
    ResponseParseError,
    SchluesselFehlt,
    call_with_backoff,
    parse_response,
    quote_in_segment,
)
from kodiak.config import (
    Codebuch,
    Config,
    KodiakError,
    KonfigurationsFehler,
    ModellConfig,
)
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.prompts import (
    SEGMENT_MARKER_END,
    SEGMENT_MARKER_START,
    response_format,
)


# --------------------------------------------------------------------------- #
# Model-facing prompt (German, NOT i18n — mirrors prompts.SYSTEM_TEMPLATE)
# --------------------------------------------------------------------------- #
# The single ``{kontext}`` slot is filled from ``codebuch.kontext``; the JSON
# braces are doubled so ``str.format`` leaves them intact.
FILTER_SYSTEM_TEMPLATE = """\
Du bist ein Assistent in einer wissenschaftlichen Inhaltsanalyse. Deine Aufgabe \
ist es, für ein einzelnes Textsegment zu entscheiden, ob es für die unten \
beschriebene Untersuchung relevant ist. Entscheide ausschließlich auf Grundlage \
des Segmenttextes.

KONTEXT DER UNTERSUCHUNG
{kontext}

REGELN
- Ein Segment ist relevant, wenn es inhaltlich zu der beschriebenen Untersuchung \
gehört; andernfalls ist es nicht relevant.
- Entscheide im Zweifel für „relevant" (lieber ein Segment zu viel behalten als \
Daten zu verlieren).
- Belege eine positive Entscheidung mit einem wörtlichen Zitat, das exakt \
(Zeichen für Zeichen) im Segment vorkommt. Erfinde keine Zitate.
- Antworte ausschließlich mit einem einzigen JSON-Objekt und ohne weiteren Text.

AUSGABEFORMAT (JSON)
{{
  "relevant": true oder false,
  "beleg": "wörtliches Zitat aus dem Segment (nur erforderlich, wenn relevant true ist)"
}}\
"""

# German correction hint appended to the user prompt for the single retry.
_RETRY_HINT = (
    "Die vorherige Antwort war ungültig. Antworte ausschließlich mit einem "
    'einzigen JSON-Objekt der Form {"relevant": true oder false, "beleg": '
    '"wörtliches Zitat aus dem Segment"}. Das Feld "beleg" ist nur erforderlich, '
    'wenn "relevant" true ist, und muss dann wörtlich (Zeichen für Zeichen) im '
    "Segment vorkommen. Gib keinen weiteren Text aus."
)

_WHITESPACE_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s")

# Relevance-source vocabulary (schema strings, NOT i18n — M4_CONTRACT §0).
SOURCE_SCHLAGWORT = "schlagwort"
SOURCE_LLM = "llm"
SOURCE_LLM_FEHLER = "llm_fehler"


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass
class FilterProgress:
    """Progress snapshot for the relevance filter (segment-level counts)."""

    done: int
    total: int


@dataclass
class FilterResult:
    """Outcome of one :func:`run_relevance_filter` invocation."""

    n_geprueft: int  # segments decided in this invocation (= relevant + irrelevant)
    n_relevant: int  # thereof kept (incl. fail-open)
    n_irrelevant: int  # thereof discarded
    n_fehler: int  # thereof fail-open due to invalid LLM answers
    n_uebersprungen: int  # already decided, skipped (resume)


# --------------------------------------------------------------------------- #
# Segment / sentence helpers (reimplemented locally — no private imports)
# --------------------------------------------------------------------------- #
def _extract_segment(user_prompt: str) -> str:
    """Recover the segment text wrapped between the segment markers."""
    start = user_prompt.find(SEGMENT_MARKER_START)
    end = user_prompt.find(SEGMENT_MARKER_END)
    if start < 0 or end < 0 or end < start:
        return user_prompt
    inner = user_prompt[start + len(SEGMENT_MARKER_START) : end]
    return inner.strip("\n")


def _first_sentence(segment: str) -> str:
    """Return the segment's first sentence (a guaranteed literal substring)."""
    parts = _SENTENCE_SPLIT_RE.split(segment, maxsplit=1)
    first = parts[0].strip()
    return first or segment.strip()


def _wrap_segment(segment_text: str) -> str:
    """Build the user prompt: the segment text between the segment markers."""
    return f"{SEGMENT_MARKER_START}\n{segment_text}\n{SEGMENT_MARKER_END}"


# --------------------------------------------------------------------------- #
# Mock provider (deterministic, offline)
# --------------------------------------------------------------------------- #
class MockRelevanceLLM:
    """Deterministic offline yes/no provider (``provider='mock'`` or force_mock).

    The verdict is ``sha256(segment_text) % 10 < 7`` (≈70 % relevant) so a run on
    a corpus keeps most segments while discarding a stable minority. The
    ``beleg`` is the segment's first sentence — always a literal substring, so a
    relevant verdict validates. Bypasses LiteLLM entirely.
    """

    def complete(
        self, system: str, user: str, *, response_format: dict | None = None
    ) -> LLMResponse:
        segment = _extract_segment(user)
        relevant = int(hashlib.sha256(segment.encode("utf-8")).hexdigest(), 16) % 10 < 7
        if relevant:
            payload = {"relevant": True, "beleg": _first_sentence(segment)}
        else:
            payload = {"relevant": False, "beleg": ""}
        content = json.dumps(payload, ensure_ascii=False)
        return LLMResponse(content=content, tokens_prompt=0, tokens_completion=0)


# --------------------------------------------------------------------------- #
# Config validation
# --------------------------------------------------------------------------- #
def validate_filter_config(config: Config) -> None:
    """Enforce filter-config consistency at runtime (localized ``KonfigurationsFehler``).

    ``RelevanzfilterConfig`` itself stays lenient so wizard-resumable configs
    load; this is where the run-time requirements are checked (M4_CONTRACT §1.1).
    """
    rf = config.relevanzfilter
    if not rf.aktiv:
        raise KonfigurationsFehler(t("error.filter.nicht_aktiv"))
    if rf.methode is None:
        raise KonfigurationsFehler(t("error.filter.methode_fehlt"))
    if rf.methode in ("schlagwoerter", "beides") and not rf.schlagwoerter:
        raise KonfigurationsFehler(
            t("error.filter.schlagwoerter_fehlen", methode=rf.methode)
        )
    if rf.methode in ("llm", "beides") and not rf.modell:
        raise KonfigurationsFehler(t("error.filter.modell_fehlt", methode=rf.methode))
    if rf.modell and not any(m.name == rf.modell for m in config.modelle):
        # The referenced model MAY be aktiv=False — filter use is independent of
        # the coding models (M4_CONTRACT §1.4).
        raise KonfigurationsFehler(t("error.filter.modell_unbekannt", name=rf.modell))


# --------------------------------------------------------------------------- #
# Keyword matching
# --------------------------------------------------------------------------- #
def _normalize_keyword(s: str) -> str:
    """Collapse whitespace runs, strip, and case-fold for keyword comparison."""
    return _WHITESPACE_RE.sub(" ", s).strip().casefold()


def keyword_match(text: str, schlagwoerter: list[str]) -> bool:
    """Return whether ANY keyword occurs (as a substring) in ``text``.

    Both sides are whitespace-collapsed and case-folded (so umlauts and casing
    are ignored). Keywords that normalize to the empty string never match.
    """
    haystack = _normalize_keyword(text)
    for keyword in schlagwoerter:
        needle = _normalize_keyword(keyword)
        if needle and needle in haystack:
            return True
    return False


# --------------------------------------------------------------------------- #
# Provider wiring + LLM decision
# --------------------------------------------------------------------------- #
def make_filter_provider(
    modell: ModellConfig, env: Mapping[str, str], *, force_mock: bool = False
):
    """Create the provider for the LLM confirmation stage.

    ``force_mock`` or ``provider == "mock"`` -> :class:`MockRelevanceLLM` (no
    network, no key). Otherwise a :class:`~kodiak.coding.LiteLLMProvider`; the API
    key is resolved from ``env[modell.key_env]`` exactly like
    ``coding.make_provider`` (raising :class:`~kodiak.coding.SchluesselFehlt` in
    German if unset). Ollama needs no key.
    """
    if force_mock or modell.provider == "mock":
        return MockRelevanceLLM()
    api_key: str | None = None
    if modell.key_env:
        api_key = env.get(modell.key_env)
        if not api_key:
            raise SchluesselFehlt(t("error.coding.key_missing", key_env=modell.key_env))
    return LiteLLMProvider(modell, api_key)


def _parse_verdict(raw: str, segment_text: str) -> tuple[bool, str | None] | None:
    """Validate one raw LLM answer into ``(relevant, beleg)`` or ``None`` if invalid.

    ``relevant`` must be a JSON boolean. When it is ``true``, ``beleg`` must be a
    string that occurs literally in the segment (:func:`quote_in_segment`).
    """
    try:
        parsed = parse_response(raw)
    except ResponseParseError:
        return None
    relevant = parsed.get("relevant")
    if not isinstance(relevant, bool):
        return None
    if relevant:
        beleg = parsed.get("beleg")
        if not isinstance(beleg, str) or not quote_in_segment(beleg, segment_text):
            return None
        return True, beleg
    return False, None


def _decide_llm(
    provider, system: str, user_base: str, segment_text: str, modell: ModellConfig
) -> tuple[bool, str, str | None, str | None]:
    """Get a validated LLM verdict, with one retry and fail-open.

    Returns ``(relevant, source, beleg, raw_response)`` where ``source`` is
    ``"llm"`` (validated) or ``"llm_fehler"`` (fail-open). A provider-level
    failure that survives backoff raises :class:`ProviderCallError` (aborts the
    run) rather than failing open — an outage must not silently discard data.
    """
    rf = response_format()
    hint: str | None = None
    raw: str | None = None
    for attempt in range(2):
        user = user_base if hint is None else f"{user_base}\n\n{hint}"
        try:
            resp = call_with_backoff(
                lambda u=user: provider.complete(system, u, response_format=rf)
            )
        except Exception as exc:  # network exhausted / non-retryable provider error
            raise ProviderCallError(
                t("error.coding.llm_call_failed", exc=exc), original=exc
            ) from exc
        raw = resp.content
        verdict = _parse_verdict(raw, segment_text)
        if verdict is not None:
            relevant, beleg = verdict
            return relevant, SOURCE_LLM, beleg, raw
        if attempt == 0:
            hint = _RETRY_HINT
    # Both attempts invalid -> fail-open: keep the segment, flag the failure.
    return True, SOURCE_LLM_FEHLER, None, raw


# --------------------------------------------------------------------------- #
# JSONL audit log
# --------------------------------------------------------------------------- #
def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class _FilterLog:
    """Append-only JSONL audit log for one filter run (thread-safe writes)."""

    def __init__(
        self,
        path: Path,
        *,
        methode: str,
        modell: str | None,
        schlagwoerter: list[str],
    ):
        self._lock = threading.Lock()
        self._fh = path.open("w", encoding="utf-8")
        self._write(
            {
                "typ": "header",
                "methode": methode,
                "modell": modell,
                "schlagwoerter": list(schlagwoerter),
                "prompt_template": FILTER_SYSTEM_TEMPLATE,
                "zeit": _utc_iso(),
            }
        )

    def _write(self, obj: dict) -> None:
        self._fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self._fh.flush()

    def line(
        self,
        *,
        segment_id: int,
        relevant: bool,
        source: str,
        beleg: str | None,
        raw_response: str | None,
    ) -> None:
        with self._lock:
            self._write(
                {
                    "segment_id": segment_id,
                    "relevant": relevant,
                    "source": source,
                    "beleg": beleg,
                    "raw_response": raw_response,
                    "zeit": _utc_iso(),
                }
            )

    def close(self) -> None:
        self._fh.close()


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def _resolve_filter_model(config: Config) -> ModellConfig:
    """Look up the configured filter model (validated to exist beforehand)."""
    name = config.relevanzfilter.modell
    for modell in config.modelle:
        if modell.name == name:
            return modell
    # validate_filter_config already guaranteed this; defensive fallback.
    raise KonfigurationsFehler(t("error.filter.modell_unbekannt", name=name))


def run_relevance_filter(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    env: Mapping[str, str],
    progress: Callable[[FilterProgress], None] | None = None,
    force_mock: bool = False,
    alle: bool = False,
    log_dir: Path | None = None,
) -> FilterResult:
    """Run the two-stage relevance filter over the undecided segments (plan §8.3).

    ``alle=True`` re-evaluates every segment (resets stored verdicts first);
    otherwise only segments with ``relevant IS NULL`` are decided (resume). Each
    verdict is committed immediately, so an interrupted run continues where it
    stopped. A provider outage that survives backoff aborts the run (already
    decided segments stay persisted) and raises a localized :class:`KodiakError`.
    """
    validate_filter_config(config)
    rf_conf = config.relevanzfilter
    methode = rf_conf.methode
    schlagwoerter = list(rf_conf.schlagwoerter)

    if alle:
        db.reset_relevance()

    total_segments = db.count_segments()
    if total_segments == 0:
        raise KodiakError(t("error.filter.keine_segmente"))

    worklist = list(db.iter_segments_with_document(relevanz="offen"))
    result = FilterResult(
        n_geprueft=0,
        n_relevant=0,
        n_irrelevant=0,
        n_fehler=0,
        n_uebersprungen=total_segments - len(worklist),
    )
    if not worklist:
        return result

    total = len(worklist)
    lock = threading.Lock()

    log: _FilterLog | None = None
    if log_dir is not None:
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        log = _FilterLog(
            log_dir / f"filter_{_utc_stamp()}.jsonl",
            methode=methode,
            modell=rf_conf.modell,
            schlagwoerter=schlagwoerter,
        )

    def commit(seg_id: int, relevant: bool, source: str, beleg, raw) -> None:
        """Persist one verdict, update counters, log, and report progress."""
        db.set_relevance(segment_id=seg_id, relevant=relevant, source=source)
        with lock:
            if relevant:
                result.n_relevant += 1
            else:
                result.n_irrelevant += 1
            if source == SOURCE_LLM_FEHLER:
                result.n_fehler += 1
            done = result.n_relevant + result.n_irrelevant
            if log is not None:
                log.line(
                    segment_id=seg_id,
                    relevant=relevant,
                    source=source,
                    beleg=beleg,
                    raw_response=raw,
                )
            if progress is not None:
                progress(FilterProgress(done=done, total=total))

    try:
        # Partition the worklist: keyword-only decisions vs. LLM confirmations.
        keyword_only: list[tuple[int, bool]] = []  # (segment_id, relevant)
        llm_segments: list[tuple[int, str]] = []  # (segment_id, segment_text)
        for seg in worklist:
            seg_id = int(seg["id"])
            text = seg["text"]
            if methode == "schlagwoerter":
                keyword_only.append((seg_id, keyword_match(text, schlagwoerter)))
            elif methode == "llm":
                llm_segments.append((seg_id, text))
            else:  # beides
                if keyword_match(text, schlagwoerter):
                    llm_segments.append((seg_id, text))
                else:
                    keyword_only.append((seg_id, False))

        # Stage 1 — keyword-only verdicts (sequential, no network).
        for seg_id, relevant in keyword_only:
            commit(seg_id, relevant, SOURCE_SCHLAGWORT, None, None)

        # Stage 2 — LLM confirmations (parallel).
        if llm_segments:
            modell = _resolve_filter_model(config)
            provider = make_filter_provider(modell, env, force_mock=force_mock)
            system = FILTER_SYSTEM_TEMPLATE.format(
                kontext=codebuch.kontext.strip()
                or "(kein zusätzlicher Kontext angegeben)"
            )
            provider_exc: ProviderCallError | None = None
            stop = threading.Event()

            def worker(seg_id: int, text: str) -> None:
                relevant, source, beleg, raw = _decide_llm(
                    provider, system, _wrap_segment(text), text, modell
                )
                commit(seg_id, relevant, source, beleg, raw)

            workers = max(1, modell.max_parallel)
            pending = iter(llm_segments)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                in_flight: set = set()

                def submit_next() -> bool:
                    try:
                        seg_id, text = next(pending)
                    except StopIteration:
                        return False
                    in_flight.add(pool.submit(worker, seg_id, text))
                    return True

                for _ in range(workers):
                    if stop.is_set() or not submit_next():
                        break
                while in_flight:
                    done_futs, in_flight = wait(in_flight, return_when=FIRST_COMPLETED)
                    for fut in done_futs:
                        try:
                            fut.result()
                        except ProviderCallError as exc:
                            provider_exc = exc
                            stop.set()
                    while not stop.is_set() and len(in_flight) < workers:
                        if not submit_next():
                            break

            if provider_exc is not None:
                # Decided segments stay persisted; a rerun resumes the rest.
                raise KodiakError(
                    t("error.filter.provider", fehler=str(provider_exc))
                )
    finally:
        if log is not None:
            log.close()

    result.n_geprueft = result.n_relevant + result.n_irrelevant
    return result
