"""LLM coding orchestration: validation, quote check, retries, parallelism, resume.

This is the most correctness-critical module of M1. It turns segments into
codings by calling one or more LLM coders in parallel, validating every answer
(JSON shape, allowed category values, literal-quote check) before it reaches
the database. Invalid answers are stored with ``valid=false`` and never enter
the analysis (see CLAUDE.md).

Key pieces (see docs/dev/M1_CONTRACT.md §1.7):

* :func:`normalize_quote` / :func:`quote_in_segment` — Unicode-robust literal
  quote matching (NFC, ignorable-code-point stripping, quote-char unification,
  whitespace collapse, case folding via ``lower``; ``...``/``…`` fragments must
  appear in order).
* :func:`parse_response` — tolerant JSON parsing with a balanced-brace fallback
  that tries the largest balanced ``{...}`` block first.
* :func:`validate_codierung` — per-variable validation into :class:`CodingResult`.
* :class:`MockLLM` — a deterministic, codebook-aware provider that emits a valid
  literal quote (the segment's first sentence); it bypasses LiteLLM entirely so
  the full validate/retry/insert path runs offline (Definition of Done run).
* :func:`make_provider` / :class:`LiteLLMProvider` — real provider wiring.
* :func:`call_with_backoff` — network retry with exponential backoff.
* :func:`build_worklist` / :func:`run_coding` — resume-aware parallel execution
  with per-variable ``INSERT OR IGNORE`` and cost accounting / cost limit.

All identifiers/docstrings are English; user-facing strings are German.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, runtime_checkable

import litellm
import requests
from litellm.exceptions import (
    APIConnectionError,
    InternalServerError,
    RateLimitError,
    ServiceUnavailableError,
    Timeout,
)

from kodiak.config import Codebuch, Config, KodiakError, ModellConfig, Variable
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.prompts import (
    SEGMENT_MARKER_END,
    SEGMENT_MARKER_START,
    Prompt,
    build_prompt,
    build_system_prompt,
    build_user_prompt,
    response_format,
)


# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #
class ResponseParseError(KodiakError):
    """Raised when an LLM response cannot be parsed into a JSON object."""


class SchluesselFehlt(KodiakError):
    """Raised when the API key env var named by ``key_env`` is not set (German)."""


class ProviderCallError(KodiakError):
    """Raised when a provider call fails at the network/provider level.

    Signals that :func:`call_with_backoff` exhausted its retries (or hit a
    non-retryable provider error). Carries a German message and the original
    exception so the orchestrator can pause the affected model (plan §10)
    without persisting any coding row for the failed item.
    """

    def __init__(self, message: str, *, original: Exception | None = None):
        super().__init__(message)
        self.original = original


# --------------------------------------------------------------------------- #
# Quote normalization + matching
# --------------------------------------------------------------------------- #
# Every quotation character (typographic and ASCII) is unified to a plain '"'
# so the model may use any of them and still match the segment verbatim.
_QUOTE_CHARS = "“”„«»‹›‚‘’\"'`´"
# Format/zero-width code points that carry no textual meaning: soft hyphen and
# the zero-width space/non-joiner/joiner/BOM. They are deleted from both sides
# so a quote split by one of them still matches the segment verbatim.
_IGNORABLE_CHARS = "­​‌‍﻿"
_TRANSLATION = {ord(c): '"' for c in _QUOTE_CHARS}
_TRANSLATION.update({ord(c): None for c in _IGNORABLE_CHARS})
_WHITESPACE_RE = re.compile(r"\s+")
_ELLIPSIS_RE = re.compile(r"\s*(?:\.\.\.|…)\s*")
# Matches any single letter or digit (Unicode-aware); used to reject belege that
# normalize to punctuation/quote characters only.
_ALNUM_RE = re.compile(r"[^\W_]")


def normalize_quote(s: str) -> str:
    """Normalize a string for robust literal comparison.

    Steps (order matters): NFC composition, deletion of ignorable code points
    (soft hyphen / zero-width characters) and unification of quote characters,
    whitespace-run collapse + strip, then ``lower`` for case-insensitivity.
    ``lower`` (not ``casefold``) is used on purpose: ``casefold`` folds ``ß`` to
    ``ss`` and would make e.g. ``Maße`` match ``Masse``. Used on BOTH the
    candidate quote and the segment before matching.
    """
    s = unicodedata.normalize("NFC", s)
    s = s.translate(_TRANSLATION)
    s = _WHITESPACE_RE.sub(" ", s).strip()
    return s.lower()


def quote_in_segment(quote: str, segment_text: str) -> bool:
    """Return whether ``quote`` occurs literally in ``segment_text``.

    Both sides are normalized (see :func:`normalize_quote`). If the quote uses an
    ellipsis (``...`` or ``…``) it is split into fragments; each fragment must
    occur in the segment in increasing order. Otherwise a plain substring test.
    """
    normalized_segment = normalize_quote(segment_text)
    if "..." in quote or "…" in quote:
        fragments = [normalize_quote(f) for f in _ELLIPSIS_RE.split(quote)]
        fragments = [f for f in fragments if f]
        if not fragments:
            return False
        pos = 0
        for fragment in fragments:
            idx = normalized_segment.find(fragment, pos)
            if idx < 0:
                return False
            pos = idx + len(fragment)
        return True
    normalized_quote = normalize_quote(quote)
    if not normalized_quote:
        return False
    return normalized_quote in normalized_segment


# --------------------------------------------------------------------------- #
# Response parsing + validation
# --------------------------------------------------------------------------- #
@dataclass
class CodingResult:
    """The validated outcome of coding one variable of one segment."""

    variable: str
    value: str | None  # str form; ordinal stored as str(int), nominal as category
    quotes: list[str]
    rationale: str | None
    valid: bool
    error: str | None  # German reason when invalid, else None


def _extract_json_candidates(raw: str) -> list[str]:
    """Return every balanced ``{...}`` block in ``raw`` (string-aware).

    Scans left to right: from each ``{`` it tries to read a balanced block. On
    success it records the block and continues after its closing brace; when a
    ``{`` never closes (unbalanced preamble brace) it restarts scanning from the
    next ``{`` so a later, well-formed object is still found. This is why e.g.
    ``Hinweis {gekuerzt}: {"codierungen": []}`` and ``Ergebnis { folgt:
    {"codierungen": []}`` still yield the intended object.
    """
    candidates: list[str] = []
    n = len(raw)
    i = 0
    while i < n:
        if raw[i] != "{":
            i += 1
            continue
        depth = 0
        in_string = False
        escape = False
        closed_at = -1
        for j in range(i, n):
            ch = raw[j]
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        closed_at = j
                        break
        if closed_at >= 0:
            candidates.append(raw[i : closed_at + 1])
            i = closed_at + 1
        else:
            i += 1  # this '{' never closes; look for the next one
    return candidates


def parse_response(raw: str) -> dict:
    """Parse an LLM response into a JSON object.

    First tries strict ``json.loads``; on failure (or a non-object result) it
    collects every balanced brace block and retries ``json.loads`` on them
    ordered largest-first, returning the first that yields a ``dict`` (contract
    §1.7 — largest balanced block). Raises :class:`ResponseParseError` (German)
    if no JSON object can be recovered.
    """
    if raw is None:
        raise ResponseParseError("Leere Antwort erhalten.")
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except (json.JSONDecodeError, ValueError):
        pass
    for block in sorted(_extract_json_candidates(raw), key=len, reverse=True):
        try:
            parsed = json.loads(block)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            continue
    raise ResponseParseError("Antwort enthält kein gültiges JSON-Objekt.")


def _has_citable_text(quote: str) -> bool:
    """Whether ``quote`` contains at least one letter or digit after normalization.

    A beleg that normalizes to only quote characters/punctuation (e.g. ``"``)
    is not a quotable fragment and would spuriously match the segment, so it is
    rejected by the caller.
    """
    return bool(_ALNUM_RE.search(normalize_quote(quote)))


def _wert_to_str(wert: object) -> str:
    """Render an answer's ``wert`` to its comparable string form."""
    if isinstance(wert, bool):
        # bool is an int subclass; keep it distinct so it fails the allowed check.
        return str(wert)
    if isinstance(wert, float) and wert.is_integer():
        return str(int(wert))
    return str(wert)


def _validate_one(
    variable: Variable, entry: dict, segment_text: str
) -> CodingResult:
    """Validate one variable's answer entry into a :class:`CodingResult`."""
    name = variable.name
    # (a) schema shape: wert / belege / begruendung present, belege is list[str].
    if "wert" not in entry:
        return CodingResult(name, None, [], None, False, f"Feld 'wert' fehlt für Variable '{name}'.")
    if "belege" not in entry:
        return CodingResult(name, None, [], None, False, f"Feld 'belege' fehlt für Variable '{name}'.")
    belege = entry.get("belege")
    if not isinstance(belege, list) or not all(isinstance(b, str) for b in belege):
        return CodingResult(
            name, None, [], None, False,
            f"Feld 'belege' für Variable '{name}' muss eine Liste wörtlicher Zitate sein.",
        )
    if "begruendung" not in entry:
        return CodingResult(
            name, None, list(belege), None, False,
            f"Feld 'begruendung' fehlt für Variable '{name}'.",
        )
    begruendung_raw = entry.get("begruendung")
    begruendung = begruendung_raw if isinstance(begruendung_raw, str) else None

    wert_str = _wert_to_str(entry["wert"])

    # (b) value must be one of the allowed categories (compared as strings).
    allowed = variable.erlaubte_werte_str()
    if wert_str not in allowed:
        return CodingResult(
            name, wert_str, list(belege), begruendung, False,
            f"Wert '{wert_str}' ist für Variable '{name}' nicht erlaubt "
            f"(erlaubt: {', '.join(allowed)}).",
        )

    # (c) every quote must appear literally in the segment.
    if not belege:
        return CodingResult(
            name, wert_str, [], begruendung, False,
            f"Für Variable '{name}' wurde kein Beleg angegeben.",
        )
    for quote in belege:
        if not _has_citable_text(quote):
            return CodingResult(
                name, wert_str, list(belege), begruendung, False,
                f"Beleg '{quote}' enthält keinen zitierfähigen Text.",
            )
        if not quote_in_segment(quote, segment_text):
            return CodingResult(
                name, wert_str, list(belege), begruendung, False,
                f"Beleg '{quote}' kommt nicht wörtlich im Segment vor.",
            )
    return CodingResult(name, wert_str, list(belege), begruendung, True, None)


def validate_codierung(
    parsed: dict, codebuch: Codebuch, segment_text: str
) -> list[CodingResult]:
    """Validate a parsed response against every variable of the codebook.

    Returns one :class:`CodingResult` per codebook variable (in codebook order).
    A variable missing from ``parsed["codierungen"]`` yields its own invalid
    result. The first failing check per variable determines the German error.
    """
    entries: dict[str, dict] = {}
    raw_list = parsed.get("codierungen")
    if isinstance(raw_list, list):
        for entry in raw_list:
            if isinstance(entry, dict):
                vname = entry.get("variable")
                if isinstance(vname, str) and vname not in entries:
                    entries[vname] = entry

    results: list[CodingResult] = []
    for variable in codebuch.variablen:
        entry = entries.get(variable.name)
        if entry is None:
            results.append(
                CodingResult(
                    variable.name, None, [], None, False,
                    f"Keine Codierung für Variable '{variable.name}' in der Antwort.",
                )
            )
            continue
        results.append(_validate_one(variable, entry, segment_text))
    return results


# --------------------------------------------------------------------------- #
# Provider abstraction
# --------------------------------------------------------------------------- #
@dataclass
class LLMResponse:
    """A provider's raw completion plus optional token accounting."""

    content: str
    tokens_prompt: int | None = None
    tokens_completion: int | None = None


@runtime_checkable
class LLMProvider(Protocol):
    """Uniform provider interface: ``(system, user) -> LLMResponse``."""

    def complete(
        self, system: str, user: str, *, response_format: dict | None = None
    ) -> LLMResponse: ...


def _model_string(modell: ModellConfig) -> str:
    """Build the LiteLLM model string for a provider (prefix routing)."""
    if modell.provider == "openai_compatible":
        return f"openai/{modell.modell_id}"
    if modell.provider == "ollama":
        return f"ollama/{modell.modell_id}"
    if modell.provider == "anthropic":
        return f"anthropic/{modell.modell_id}"
    return modell.modell_id or modell.name


class LiteLLMProvider:
    """Real provider backed by ``litellm.completion`` (any OpenAI-compatible API)."""

    def __init__(self, modell: ModellConfig, api_key: str | None):
        self.modell = modell
        self.api_key = api_key
        self.model_string = _model_string(modell)

    def complete(
        self, system: str, user: str, *, response_format: dict | None = None
    ) -> LLMResponse:
        kwargs: dict = {
            "model": self.model_string,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.modell.temperature,
        }
        if self.modell.max_tokens is not None:
            kwargs["max_tokens"] = self.modell.max_tokens
        if self.modell.base_url:
            kwargs["api_base"] = self.modell.base_url
        if self.api_key:
            kwargs["api_key"] = self.api_key
        if response_format:
            kwargs["response_format"] = response_format
        # Reproducibility (plan §8.4): request a fixed seed where the provider
        # supports it; ``drop_params`` makes LiteLLM silently drop ``seed`` (and
        # any other unsupported kwarg) for providers that do not accept it.
        if self.modell.seed is not None:
            kwargs["seed"] = self.modell.seed
        kwargs["drop_params"] = True

        resp = litellm.completion(**kwargs)
        content = resp.choices[0].message.content or ""
        usage = getattr(resp, "usage", None)
        tokens_prompt = getattr(usage, "prompt_tokens", None) if usage else None
        tokens_completion = getattr(usage, "completion_tokens", None) if usage else None
        return LLMResponse(
            content=content,
            tokens_prompt=tokens_prompt,
            tokens_completion=tokens_completion,
        )


def query_ollama_metadata(modell: ModellConfig, *, timeout: float = 5.0) -> dict:
    """Best-effort Ollama model metadata (digest + quantization) for repro logging.

    The API root is ``modell.base_url`` with a single trailing ``/v1`` stripped
    (OpenAI-compatible base URLs point at ``.../v1``; Ollama's native endpoints
    live at the root), falling back to ``http://localhost:11434``. The digest is
    read from ``GET {root}/api/tags`` by matching ``models[].name`` against
    ``modell.modell_id`` (also accepting the ``<id>:latest`` form and vice
    versa); the quantization level from ``POST {root}/api/show`` with
    ``{"model": modell_id}`` via ``details.quantization_level``.

    This never blocks a coding run: any failure (network, JSON, missing keys)
    yields ``None`` for the affected value and the function NEVER raises. The two
    endpoints are probed independently, so a failing ``/api/show`` still keeps a
    digest obtained from ``/api/tags``.
    """
    result: dict = {"ollama_digest": None, "ollama_quantisierung": None}
    modell_id = modell.modell_id
    if not modell_id:
        return result

    root = (modell.base_url or "").rstrip("/")
    if root.endswith("/v1"):
        root = root[: -len("/v1")]
    if not root:
        root = "http://localhost:11434"

    # Names that should be treated as identical to the configured model id.
    candidates = {modell_id}
    if modell_id.endswith(":latest"):
        candidates.add(modell_id[: -len(":latest")])
    else:
        candidates.add(f"{modell_id}:latest")

    try:
        resp = requests.get(f"{root}/api/tags", timeout=timeout)
        resp.raise_for_status()
        for entry in resp.json().get("models") or []:
            if entry.get("name") in candidates:
                digest = entry.get("digest")
                result["ollama_digest"] = digest if isinstance(digest, str) else None
                break
    except Exception:
        pass  # leave digest as None

    try:
        resp = requests.post(
            f"{root}/api/show", json={"model": modell_id}, timeout=timeout
        )
        resp.raise_for_status()
        details = resp.json().get("details") or {}
        quant = details.get("quantization_level")
        result["ollama_quantisierung"] = quant if isinstance(quant, str) else None
    except Exception:
        pass  # leave quantization as None

    return result


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s")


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


class MockLLM:
    """Deterministic, codebook-aware provider used for offline runs and tests.

    For each variable it derives a category index from ``sha256`` over
    ``(segment, variable_name, model_name)`` so two mock coders disagree enough
    to yield a non-degenerate inter-coder alpha. Every quote is the segment's
    first sentence, i.e. a literal substring — so answers always validate.
    Bypasses LiteLLM entirely.
    """

    def __init__(self, modell: ModellConfig, codebuch: Codebuch):
        self.modell = modell
        self.name = modell.name
        self.codebuch = codebuch

    def complete(
        self, system: str, user: str, *, response_format: dict | None = None
    ) -> LLMResponse:
        segment = _extract_segment(user)
        beleg = _first_sentence(segment)
        codierungen = []
        for variable in self.codebuch.variablen:
            kategorien = variable.kategorien
            seed = f"{segment}\x00{variable.name}\x00{self.name}".encode("utf-8")
            idx = int(hashlib.sha256(seed).hexdigest(), 16) % len(kategorien)
            codierungen.append(
                {
                    "variable": variable.name,
                    "wert": kategorien[idx].wert,
                    "belege": [beleg],
                    "begruendung": "Automatisch erzeugte Testcodierung (Mock).",
                }
            )
        content = json.dumps({"codierungen": codierungen}, ensure_ascii=False)
        return LLMResponse(content=content, tokens_prompt=0, tokens_completion=0)


def make_provider(
    modell: ModellConfig, codebuch: Codebuch, env: Mapping[str, str]
) -> LLMProvider:
    """Create the provider for a model.

    ``provider == "mock"`` returns a :class:`MockLLM` (no network). Otherwise the
    API key is resolved from ``env[modell.key_env]`` (raising
    :class:`SchluesselFehlt` in German if unset); Ollama needs no key.
    """
    if modell.provider == "mock":
        return MockLLM(modell, codebuch)
    api_key: str | None = None
    if modell.key_env:
        api_key = env.get(modell.key_env)
        if not api_key:
            raise SchluesselFehlt(t("error.coding.key_missing", key_env=modell.key_env))
    return LiteLLMProvider(modell, api_key)


def test_connection(
    modell: ModellConfig, *, env: Mapping[str, str]
) -> tuple[bool, str]:
    """Probe a model's provider with a single minimal completion.

    Returns ``(ok, detail)`` and never raises. ``mock`` succeeds without any
    network. A missing API key (per :func:`make_provider` rules) returns
    ``(False, message)``. Otherwise exactly ONE completion is issued — no
    ``response_format``, no backoff/retry, because fast feedback is the point.
    On success the stripped model reply (max 100 chars) is returned; on any
    error the localized provider message (reusing the Ollama-hint logic). The
    detail string is technical payload for the UI to wrap.
    """
    if modell.provider == "mock":
        return (True, "mock")
    api_key: str | None = None
    if modell.key_env:
        api_key = env.get(modell.key_env)
        if not api_key:
            return (
                False,
                str(SchluesselFehlt(t("error.coding.key_missing", key_env=modell.key_env))),
            )
    provider = LiteLLMProvider(modell, api_key)
    try:
        resp = provider.complete("Connection test.", "Reply with OK.")
    except Exception as exc:  # any provider/network error -> failed connection
        return (False, _provider_error_message(modell, exc))
    return (True, (resp.content or "").strip()[:100])


# --------------------------------------------------------------------------- #
# Network backoff
# --------------------------------------------------------------------------- #
_RETRYABLE_EXCEPTIONS: tuple[type[Exception], ...] = (
    RateLimitError,
    APIConnectionError,
    Timeout,
    InternalServerError,
    ServiceUnavailableError,
)


def call_with_backoff(
    fn: Callable[[], LLMResponse], *, max_attempts: int = 5
) -> LLMResponse:
    """Call ``fn`` retrying retryable LiteLLM errors with exponential backoff.

    Sleeps ``min(2**attempt, 30)`` seconds between attempts (attempt counted from
    the first failure) and re-raises after ``max_attempts`` calls. Non-retryable
    exceptions propagate immediately.
    """
    attempt = 0
    while True:
        try:
            return fn()
        except _RETRYABLE_EXCEPTIONS:
            attempt += 1
            if attempt >= max_attempts:
                raise
            time.sleep(min(2**attempt, 30))


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
@dataclass
class WorkItem:
    """One unit of work: code ``missing_variables`` of a segment with a coder."""

    segment_id: int
    segment_text: str
    titel: str | None
    datum: str | None
    coder_id: int
    modell: ModellConfig
    repeat_index: int
    missing_variables: list[str]


@dataclass
class CodingProgress:
    """Progress snapshot for one model (variable-level counts)."""

    modell: str
    done: int
    total: int
    ok: int
    invalid: int


def build_worklist(
    db: Database,
    *,
    prompt_version_id: int,
    coders: list[tuple[int, ModellConfig]],
    variablen: list[str],
    wiederholungen: int,
    only_relevant: bool,
    segment_ids: set[int] | None = None,
) -> list[WorkItem]:
    """Diff the desired codings against what already exists (resume worklist).

    For every segment × coder × repeat, collect the variables not yet coded for
    this prompt version; emit a :class:`WorkItem` only if at least one is missing.

    ``segment_ids`` restricts the worklist to that subset of segment ids (used by
    the pilot mode, which codes only a small random sample). ``None`` (the
    default) includes every segment, i.e. behaviour is byte-identical to a run
    without the parameter.
    """
    existing = db.existing_coding_keys(prompt_version_id)
    items: list[WorkItem] = []
    segments = list(db.iter_segments_with_document(only_relevant=only_relevant))
    for seg in segments:
        segment_id = int(seg["id"])
        if segment_ids is not None and segment_id not in segment_ids:
            continue
        segment_text = seg["text"]
        titel = seg["title"]
        datum = seg["date"]
        for coder_id, modell in coders:
            for repeat in range(wiederholungen):
                missing = [
                    v
                    for v in variablen
                    if (segment_id, coder_id, v, repeat) not in existing
                ]
                if missing:
                    items.append(
                        WorkItem(
                            segment_id=segment_id,
                            segment_text=segment_text,
                            titel=titel,
                            datum=datum,
                            coder_id=coder_id,
                            modell=modell,
                            repeat_index=repeat,
                            missing_variables=missing,
                        )
                    )
    return items


def _coder_params(modell: ModellConfig) -> dict:
    """Reproducibility metadata stored on the coder row."""
    return {
        "temperature": modell.temperature,
        "seed": modell.seed,
        "max_tokens": modell.max_tokens,
        "max_parallel": modell.max_parallel,
        "base_url": modell.base_url,
    }


def _provider_error_message(modell: ModellConfig, exc: Exception) -> str:
    """Localized error for a failed provider call (with an Ollama-specific hint)."""
    if modell.provider == "ollama" and isinstance(exc, APIConnectionError):
        return t("error.coding.ollama_unreachable", exc=exc)
    return t("error.coding.llm_call_failed", exc=exc)


def _build_hint(results_by_var: dict[str, CodingResult], invalid: list[str]) -> str:
    """Assemble a German correction hint for a content-retry."""
    lines = ["Die vorherige Antwort war fehlerhaft. Bitte korrigiere Folgendes:"]
    for v in invalid:
        result = results_by_var.get(v)
        reason = result.error if result and result.error else "unbekannter Fehler"
        lines.append(f"- Variable '{v}': {reason}")
    lines.append("Gib erneut ausschließlich das JSON-Objekt im vorgegebenen Format aus.")
    return "\n".join(lines)


def _code_item(
    provider: LLMProvider,
    prompt: Prompt,
    item: WorkItem,
    codebuch: Codebuch,
    modell: ModellConfig,
    rf: dict,
) -> tuple[dict[str, CodingResult], dict]:
    """Run one work item with at most one content-retry.

    Returns ``(results_by_var, call_info)`` where ``results_by_var`` maps each
    missing variable to its :class:`CodingResult` and ``call_info`` carries
    ``raw`` / ``n_calls`` / token counts for stats and cost accounting.

    A provider-level failure (retries exhausted / non-retryable) raises
    :class:`ProviderCallError` instead of persisting invalid rows, so the caller
    can pause the model and leave the UNIQUE keys missing for the next run.

    The content-retry is a *merge*: variables that were already valid on an
    earlier attempt are preserved; only the still-invalid variables take their
    outcome from the retry. A garbage retry therefore cannot downgrade a
    variable that validated on the first attempt.
    """
    n_calls = 0
    tokens_prompt = 0
    tokens_completion = 0
    raw: str | None = None
    hint: str | None = None
    results_by_var: dict[str, CodingResult] = {}
    pending = list(item.missing_variables)
    max_content_attempts = 2

    for attempt in range(max_content_attempts):
        user = prompt.user if hint is None else f"{prompt.user}\n\n{hint}"
        n_calls += 1
        try:
            resp = call_with_backoff(
                lambda u=user: provider.complete(prompt.system, u, response_format=rf)
            )
        except Exception as exc:  # network exhausted / non-retryable provider error
            raise ProviderCallError(
                _provider_error_message(modell, exc), original=exc
            ) from exc

        raw = resp.content
        tokens_prompt += resp.tokens_prompt or 0
        tokens_completion += resp.tokens_completion or 0

        try:
            parsed = parse_response(raw)
            all_results = validate_codierung(parsed, codebuch, item.segment_text)
            by_name = {r.variable: r for r in all_results}
            attempt_results = {
                v: by_name.get(
                    v,
                    CodingResult(
                        v, None, [], None, False,
                        f"Keine Codierung für Variable '{v}' erhalten.",
                    ),
                )
                for v in pending
            }
        except ResponseParseError as exc:
            attempt_results = {
                v: CodingResult(v, None, [], None, False, f"Antwort nicht lesbar: {exc}")
                for v in pending
            }

        # Merge: only still-pending variables adopt this attempt's outcome;
        # variables validated on an earlier attempt keep their result.
        for v in pending:
            results_by_var[v] = attempt_results[v]
        pending = [v for v in pending if not results_by_var[v].valid]
        if not pending:
            break
        if attempt < max_content_attempts - 1:
            hint = _build_hint(results_by_var, pending)

    call_info = {
        "raw": raw,
        "n_calls": n_calls,
        "tokens": tokens_prompt + tokens_completion,
        "tokens_prompt": tokens_prompt,
        "tokens_completion": tokens_completion,
    }
    return results_by_var, call_info


def _item_cost(
    modell: ModellConfig, tokens_prompt: int, tokens_completion: int
) -> float:
    """Cost of one call in EUR from token counts and configured prices (0 if none)."""
    if modell.provider == "mock":
        return 0.0
    cost = 0.0
    if modell.preis_prompt_eur_pro_1k and tokens_prompt:
        cost += tokens_prompt / 1000.0 * modell.preis_prompt_eur_pro_1k
    if modell.preis_completion_eur_pro_1k and tokens_completion:
        cost += tokens_completion / 1000.0 * modell.preis_completion_eur_pro_1k
    return cost


def _estimate_call_tokens(prompt: Prompt, raw: str | None, n_calls: int) -> tuple[int, int]:
    """Fallback (prompt, completion) token estimate from characters/4 (plan §8.4).

    Used for runtime cost accounting when a priced provider returns a completion
    without token usage, so ``total_kosten`` still grows and the
    ``kostenlimit_eur`` runtime stop can fire. Multiplied by ``n_calls`` to cover
    content-retries within the item.
    """
    n = max(1, n_calls)
    est_prompt = int((len(prompt.system) + len(prompt.user)) / 4 * n)
    est_completion = int(len(raw or "") / 4 * n)
    return est_prompt, est_completion


def run_coding(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    prompt_version_id: int,
    env: Mapping[str, str],
    progress: Callable[[CodingProgress], None] | None = None,
    force_mock: bool = False,
    segment_ids: set[int] | None = None,
    log_dir: Path | None = None,
    system_template: str | None = None,
) -> dict[str, dict]:
    """Code all segments with every active model, resume-safe and in parallel.

    Each model gets its own coder row, run, worklist (diff against existing
    codings) and :class:`~concurrent.futures.ThreadPoolExecutor` sized by
    ``max_parallel``. One call codes all of a segment's missing variables; each
    is inserted via ``INSERT OR IGNORE`` (so a crash mid-insert is repaired on
    the next run). Cost is accumulated across models; exceeding
    ``codierung.kostenlimit_eur`` stops submitting new items (running finish) and
    marks the run ``stopped``.

    Failure handling (plan §10):

    * A provider-level failure (:class:`ProviderCallError`) pauses *this* model:
      no coding row is written for the failed item (its UNIQUE key stays missing
      so the next run refills it), no further items are submitted, in-flight
      items still finish, and the run ends ``error`` with a ``n_provider_fehler``
      count and a German ``fehler`` message in its stats. Other models continue.
    * Any other unexpected worker exception finishes the run ``error`` (partial
      stats) and is re-raised.

    With ``force_mock`` a non-mock model is coded under a *separate* coder
    identity ``"<name> (mock)"`` with ``provider="mock"`` so mock output never
    masquerades as the real model in the worklist, export or reliability;
    models already configured as ``mock`` keep their name. Returns per-coder
    stats keyed by the (possibly mock-suffixed) coder name.

    ``segment_ids`` (default ``None`` → every segment) restricts coding to that
    subset of segment ids; it is forwarded verbatim to :func:`build_worklist`.
    The pilot mode uses it to code only a small random sample. Resume semantics
    are unchanged: the UNIQUE constraint still governs what is (re)coded, so a
    later unrestricted run fills exactly the complement without re-coding the
    subset.

    Relevance gating (M4): when ``config.relevanzfilter.aktiv`` only ``relevant=1``
    segments are coded. The run refuses to start while any segment is still
    undecided (``offen > 0`` → ``filter_ausstehend``) or when the filter discarded
    everything (``keine_relevanten``); this guard fires even when ``segment_ids``
    is passed, since pilot samples are drawn post-filter.

    ``log_dir`` (default ``None``): when set, each run appends one JSONL line per
    completed LLM call to ``log_dir/lauf_<run_id>.jsonl`` (raw response + valid/
    invalid variables, or a provider-error line), guarded by one lock per file.

    ``system_template`` (default ``None`` → the fixed :data:`SYSTEM_TEMPLATE`):
    the prompt-stability module (plan §8.9) passes a paraphrased scaffold here so
    the same segments are coded under an alternative system prompt. The caller
    must supply a matching ``prompt_version_id`` (hashed over that template), so
    resume, export and reliability keep paraphrase codings strictly separate.
    """
    variablen = codebuch.variablen_namen()
    wiederholungen = config.codierung.wiederholungen
    dokument_kontext = config.codierung.dokument_kontext
    kostenlimit = config.codierung.kostenlimit_eur
    rf = response_format()

    # Relevance gating: refuse to code while the filter left segments undecided,
    # or when it discarded everything. Checked once up front (also with a pilot
    # ``segment_ids`` subset, which is itself drawn from relevant segments).
    if config.relevanzfilter.aktiv:
        counts = db.count_segments_by_relevance()
        if counts["offen"] > 0:
            raise KodiakError(t("error.coding.filter_ausstehend", n=counts["offen"]))
        if counts["relevant"] == 0:
            raise KodiakError(t("error.coding.keine_relevanten"))

    results: dict[str, dict] = {}
    total_kosten = 0.0
    stopped = False

    for modell in config.aktive_modelle():
        # force_mock coerces a real model to a *separate* mock coder identity so
        # mock data never satisfies the real run's resume diff. A model already
        # configured as mock keeps its name.
        if force_mock and modell.provider != "mock":
            effective = modell.model_copy(
                update={"provider": "mock", "name": f"{modell.name} (mock)"}
            )
        else:
            effective = modell
        modell_name = effective.name
        params = _coder_params(modell)
        # Ollama digest/quantization are best-effort repro metadata captured at
        # run start (never blocks a run). mock/force-mock coders skip the query.
        if effective.provider == "ollama":
            params = {**params, **query_ollama_metadata(modell)}
        coder_id = db.get_or_create_coder(
            type="llm",
            name=effective.name,
            provider=effective.provider,
            model=modell.modell_id,
            params=params,
            active=True,
        )

        stats = {
            "n_ok": 0,
            "n_invalid": 0,
            "n_calls": 0,
            "tokens": 0,
            "kosten_eur": 0.0,
            "n_provider_fehler": 0,
        }

        # Already over budget from a previous model: record an empty stopped run.
        if stopped:
            run_id = db.create_run(coder_id=coder_id, prompt_version_id=prompt_version_id)
            db.finish_run(run_id, status="stopped", stats=stats)
            results[modell_name] = stats
            continue

        provider = make_provider(effective, codebuch, env)
        run_id = db.create_run(coder_id=coder_id, prompt_version_id=prompt_version_id)

        # Full-archival audit trail (plan §8.8/§9): one JSONL line per completed
        # LLM call. One lock per run file because workers append concurrently.
        log_path: Path | None = None
        log_lock = threading.Lock()
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / f"lauf_{run_id}.jsonl"

        def log_call(record: dict) -> None:
            if log_path is None:
                return
            line = json.dumps(record, ensure_ascii=False)
            with log_lock:
                with log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")

        stats_lock = threading.Lock()
        stop_event = threading.Event()  # cost limit reached
        provider_fail_event = threading.Event()  # provider outage -> pause model
        usage_estimated_event = threading.Event()  # provider omitted token usage

        def worker(item: WorkItem) -> None:
            nonlocal total_kosten
            prompt = build_prompt(
                codebuch,
                item.segment_text,
                dokument_kontext=dokument_kontext,
                titel=item.titel,
                datum=item.datum,
                template=system_template,
            )
            try:
                results_by_var, call_info = _code_item(
                    provider, prompt, item, codebuch, effective, rf
                )
            except ProviderCallError as exc:
                # Provider outage: persist nothing (leave the UNIQUE keys missing
                # for the next run) and pause this model.
                with stats_lock:
                    stats["n_provider_fehler"] += 1
                    stats.setdefault("fehler", str(exc))
                log_call(
                    {
                        "segment_id": item.segment_id,
                        "repeat_index": item.repeat_index,
                        "zeit": datetime.now(timezone.utc).isoformat(),
                        "fehler": str(exc),
                    }
                )
                provider_fail_event.set()
                return
            for var in item.missing_variables:
                res = results_by_var.get(var) or CodingResult(
                    var, None, [], None, False, "Keine Codierung erhalten."
                )
                db.insert_coding(
                    segment_id=item.segment_id,
                    coder_id=coder_id,
                    run_id=run_id,
                    prompt_version_id=prompt_version_id,
                    variable=var,
                    value=res.value,
                    quotes=res.quotes,
                    rationale=res.rationale,
                    raw_response=call_info["raw"],
                    valid=res.valid,
                    error=res.error,
                    repeat_index=item.repeat_index,
                )
            valide = [
                v
                for v in item.missing_variables
                if (r := results_by_var.get(v)) is not None and r.valid
            ]
            invalide = [v for v in item.missing_variables if v not in valide]
            log_call(
                {
                    "segment_id": item.segment_id,
                    "repeat_index": item.repeat_index,
                    "zeit": datetime.now(timezone.utc).isoformat(),
                    "raw_response": call_info["raw"],
                    "valide_variablen": valide,
                    "invalide_variablen": invalide,
                }
            )
            tok_prompt = call_info["tokens_prompt"]
            tok_completion = call_info["tokens_completion"]
            # Cost-limit hardening (plan §8.4): a priced provider that returns no
            # token usage would leave cost at 0, silently disabling the runtime
            # kostenlimit stop. Fall back to a characters/4 estimate so the cap
            # stays active; the mock short-circuit in _item_cost is untouched.
            priced = bool(
                effective.preis_prompt_eur_pro_1k
                or effective.preis_completion_eur_pro_1k
            )
            if (
                effective.provider != "mock"
                and priced
                and (tok_prompt + tok_completion) == 0
                and call_info["raw"]
            ):
                tok_prompt, tok_completion = _estimate_call_tokens(
                    prompt, call_info["raw"], call_info["n_calls"]
                )
                usage_estimated_event.set()
            cost = _item_cost(effective, tok_prompt, tok_completion)
            with stats_lock:
                stats["n_calls"] += call_info["n_calls"]
                stats["tokens"] += call_info["tokens"]
                for var in item.missing_variables:
                    res = results_by_var.get(var)
                    if res is not None and res.valid:
                        stats["n_ok"] += 1
                    else:
                        stats["n_invalid"] += 1
                stats["kosten_eur"] += cost
                total_kosten += cost
                if kostenlimit is not None and total_kosten >= kostenlimit:
                    stop_event.set()
                if progress is not None:
                    progress(
                        CodingProgress(
                            modell=modell_name,
                            done=stats["n_ok"] + stats["n_invalid"],
                            total=total,
                            ok=stats["n_ok"],
                            invalid=stats["n_invalid"],
                        )
                    )

        try:
            worklist = build_worklist(
                db,
                prompt_version_id=prompt_version_id,
                coders=[(coder_id, effective)],
                variablen=variablen,
                wiederholungen=wiederholungen,
                only_relevant=config.relevanzfilter.aktiv,  # M4: code only relevant.
                segment_ids=segment_ids,
            )
            total = sum(len(item.missing_variables) for item in worklist)

            workers = max(1, effective.max_parallel)
            pending = iter(worklist)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                in_flight: set = set()

                def submit_next() -> bool:
                    try:
                        item = next(pending)
                    except StopIteration:
                        return False
                    in_flight.add(pool.submit(worker, item))
                    return True

                def halted() -> bool:
                    return stop_event.is_set() or provider_fail_event.is_set()

                for _ in range(workers):
                    if halted() or not submit_next():
                        break
                while in_flight:
                    done, in_flight = wait(in_flight, return_when=FIRST_COMPLETED)
                    for fut in done:
                        fut.result()  # surface unexpected worker errors
                    while len(in_flight) < workers:
                        if halted() or not submit_next():
                            break

            if provider_fail_event.is_set():
                status = "error"
            elif stop_event.is_set():
                status = "stopped"
            else:
                status = "ok"
            db.finish_run(run_id, status=status, stats=stats)
            if usage_estimated_event.is_set():
                # One warning per model/run: the cost figure is an estimate but
                # the kostenlimit stop stayed active (see the worker fallback).
                print(
                    t("warn.coding.usage_missing_estimated", model=modell_name),
                    file=sys.stderr,
                )
        except Exception:
            # Unexpected worker failure (e.g. raising progress callback, sqlite
            # I/O error): mark the run errored with partial stats, then re-raise.
            db.finish_run(run_id, status="error", stats=stats)
            raise

        results[modell_name] = stats
        if stop_event.is_set():
            stopped = True

    return results


def estimate_cost(
    config: Config, codebuch: Codebuch, n_segments: int
) -> dict[str, float]:
    """Rough per-model EUR cost estimate for coding ``n_segments`` segments.

    Prompt tokens ≈ ``(len(system)+len(user))/4`` per call × ``n_segments`` × k;
    completion is estimated per variable. Models without prices or the mock
    provider contribute 0.0.
    """
    system = build_system_prompt(codebuch)
    user = build_user_prompt("X" * 600)
    k = config.codierung.wiederholungen
    n_calls = max(0, n_segments) * k
    est_prompt_tokens = (len(system) + len(user)) / 4.0 * n_calls
    est_completion_tokens = 80.0 * len(codebuch.variablen) * n_calls

    out: dict[str, float] = {}
    for modell in config.aktive_modelle():
        if modell.provider == "mock":
            out[modell.name] = 0.0
            continue
        cost = 0.0
        if modell.preis_prompt_eur_pro_1k:
            cost += est_prompt_tokens / 1000.0 * modell.preis_prompt_eur_pro_1k
        if modell.preis_completion_eur_pro_1k:
            cost += est_completion_tokens / 1000.0 * modell.preis_completion_eur_pro_1k
        out[modell.name] = cost
    return out
