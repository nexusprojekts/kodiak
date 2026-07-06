"""Prompt-stability module (plan §8.9): inter-prompt reliability, diagnostic only.

The system-prompt *scaffold* (:data:`kodiak.prompts.SYSTEM_TEMPLATE`) is
paraphrased ``n`` times — the codebook definitions, categories, distinction
rules and anchor examples are filled into the three placeholders unchanged, only
the surrounding prose differs. A random subsample of segments is then coded once
with every variant (original + paraphrases) by every active model, and
Krippendorff's alpha is computed *across the variants* per model × variable.

This measures how sensitive the coding is to the exact wording of the prompt
(Barrie, Palaiologou & Törnberg 2024). It is **diagnostic**: it is never a
validity claim and never a claim about the reliability of the coded data
(CLAUDE.md "Niemals"). Paraphrase codings live under their own prompt versions
(distinct hashes) and are therefore excluded from every export and every
reportable alpha automatically; the analyze/pruefliste fallbacks are additionally
scoped to the fixed skeleton (see :meth:`kodiak.db.Database.latest_prompt_version_id`).

The paraphrases are stored in a user-editable YAML file
(:data:`PARAPHRASE_FILENAME`) next to ``config.yaml``; editing a paraphrase
changes its hash and thus its prompt version automatically on the next run.

All identifiers/docstrings are English; the meta-prompt and the scaffold text are
German because they are model input. User-facing messages go through
``kodiak.i18n.t``.
"""

from __future__ import annotations

import json
import random
import string
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml

from kodiak.coding import CodingProgress, make_provider, parse_response, run_coding
from kodiak.config import Codebuch, Config, KodiakError, KonfigurationsFehler
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.prompts import (
    SYSTEM_TEMPLATE,
    prompt_version_hash,
    render_template_text,
    response_format,
)
from kodiak.reliability import krippendorff_alpha


# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
STABILITY_SEED = 12345
PARAPHRASE_FILENAME = "stabilitaet_paraphrasen.yaml"  # lives next to config.yaml

# The three load-bearing format slots that every scaffold (original + each
# paraphrase) must contain exactly once — see :data:`SYSTEM_TEMPLATE`.
_REQUIRED_FIELDS = Counter(["kontext", "codebuch", "schema"])

# Meta-prompt (German — the scaffold itself is German). The literal braces of the
# placeholder names and of the JSON example are intentional; this string is only
# ever sent verbatim to the model (never passed through ``str.format``).
_META_SYSTEM = """\
Du bist ein Assistent für wissenschaftliche Methodik in der qualitativen \
Inhaltsanalyse. Deine Aufgabe ist es, ein System-Prompt-Gerüst sprachlich \
umzuformulieren, ohne seine Bedeutung, seine Anweisungen oder seine Rolle zu \
verändern.

WICHTIGE REGELN
- Bewahre den Sinn und die Rolle jeder Anweisung vollständig; formuliere nur \
die Prosa um.
- Die Platzhalter {kontext}, {codebuch} und {schema} müssen in jeder \
Umformulierung jeweils genau einmal wörtlich und unverändert erhalten bleiben.
- Verändere die Bedeutung der Codier-Regeln nicht und füge keine neuen Regeln \
hinzu.
- Antworte ausschließlich mit einem einzigen JSON-Objekt der Form \
{"paraphrasen": ["...", "..."]} und ohne weiteren Text.\
"""


def _meta_user(n: int) -> str:
    """Build the user half of the paraphrase request (only ``n`` interpolated)."""
    return (
        f"Erzeuge genau {n} verschiedene Umformulierungen des folgenden "
        "System-Prompt-Gerüsts. Gib sie als JSON-Liste unter dem Schlüssel "
        '"paraphrasen" zurück:\n\n' + SYSTEM_TEMPLATE
    )


# --------------------------------------------------------------------------- #
# Result dataclass
# --------------------------------------------------------------------------- #
@dataclass
class StabilityRunResult:
    """Outcome of :func:`run_stability` (returned to the CLI / UI, never printed)."""

    json_path: Path | None  # ergebnisse/stabilitaet.json (None when nur_erzeugen)
    paraphrase_path: Path
    generated: bool  # paraphrases freshly generated this call
    n_segments: int
    varianten: list[dict]  # [{"label", "hash", "prompt_version_id"}, ...]
    # model -> variable -> {"alpha", "n_units", "n_varianten", "messniveau"}
    alphas: dict[str, dict[str, dict]]
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Paraphrase generation / validation / persistence
# --------------------------------------------------------------------------- #
def _mock_paraphrases(n: int) -> list[str]:
    """Deterministic mock variants: the scaffold with a suffix on its first line.

    Produces ``n`` valid scaffolds (all three placeholders untouched) with
    distinct hashes and no LLM call — used by ``--mock`` runs and tests.
    """
    out: list[str] = []
    lines = SYSTEM_TEMPLATE.split("\n")
    for i in range(1, n + 1):
        variant = list(lines)
        variant[0] = f"{variant[0]} (Mock-Paraphrase {i})"
        out.append("\n".join(variant))
    return out


def generate_paraphrases(
    config: Config,
    codebuch: Codebuch,
    *,
    env: Mapping[str, str],
    force_mock: bool = False,
) -> tuple[list[str], str]:
    """Generate ``config.stabilitaet.paraphrasen`` paraphrases of the scaffold.

    Uses the first active model (``config.aktive_modelle()[0]``). Returns
    ``(paraphrases, generator_name)``. On the mock path (``force_mock`` or a
    ``mock`` provider) deterministic variants are produced without any network
    call. On the real path the model is asked for a JSON ``{"paraphrasen": [...]}``
    object (one retry on parse failure); a persistent parse failure raises
    :class:`KodiakError` with ``error.stability.erzeugung_fehlgeschlagen``. Raises
    :class:`KonfigurationsFehler` when no model is active.
    """
    aktive = config.aktive_modelle()
    if not aktive:
        raise KonfigurationsFehler(t("error.config.no_active_models"))
    modell = aktive[0]
    n = config.stabilitaet.paraphrasen

    if force_mock or modell.provider == "mock":
        return _mock_paraphrases(n), modell.name

    provider = make_provider(modell, codebuch, env)
    rf = response_format()
    last_error: str = ""
    for _attempt in range(2):
        try:
            resp = provider.complete(_META_SYSTEM, _meta_user(n), response_format=rf)
            parsed = parse_response(resp.content or "")
            items = parsed.get("paraphrasen")
            if not isinstance(items, list) or not items:
                raise ValueError("missing or empty 'paraphrasen' list")
            return [str(p) for p in items], modell.name
        except Exception as exc:  # parse / shape failure -> one retry, then abort
            last_error = str(exc)
    raise KodiakError(
        t("error.stability.erzeugung_fehlgeschlagen", grund=last_error)
    )


def _validate_paraphrase(text: str, index: int) -> None:
    """Raise ``error.stability.paraphrase_ungueltig`` unless ``text`` is a valid scaffold.

    ``text`` must contain exactly the three format fields ``{kontext}``,
    ``{codebuch}`` and ``{schema}`` — each exactly once and nothing else. A
    malformed format string (e.g. an unmatched brace) is invalid too. ``index``
    is 1-based (surfaced to the user).
    """
    try:
        fields = [
            name
            for _literal, name, _spec, _conv in string.Formatter().parse(text)
            if name is not None
        ]
    except ValueError as exc:  # unbalanced/invalid brace -> not usable as scaffold
        raise KodiakError(
            t("error.stability.paraphrase_ungueltig", index=index)
        ) from exc
    if Counter(fields) != _REQUIRED_FIELDS:
        raise KodiakError(t("error.stability.paraphrase_ungueltig", index=index))


def save_paraphrases(path: Path, paraphrasen: list[str], *, erzeugt_von: str) -> None:
    """Write the paraphrase file (``erzeugt_am``/``erzeugt_von``/``paraphrasen``)."""
    data = {
        "erzeugt_am": datetime.now(timezone.utc).isoformat(),
        "erzeugt_von": erzeugt_von,
        "paraphrasen": list(paraphrasen),
    }
    Path(path).write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )


def load_paraphrases(path: Path) -> list[str]:
    """Read the paraphrase list from ``path`` (localized errors on any problem).

    File-level problems (unreadable, not YAML, not a mapping, missing/empty
    ``paraphrasen`` list) raise :class:`KodiakError` with
    ``error.stability.datei_ungueltig``. Placeholder validation is the caller's
    job (see :func:`_validate_paraphrase`).
    """
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise KodiakError(
            t("error.stability.datei_ungueltig", pfad=path, grund=exc)
        ) from exc
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise KodiakError(
            t("error.stability.datei_ungueltig", pfad=path, grund=exc)
        ) from exc
    if not isinstance(data, dict):
        raise KodiakError(
            t("error.stability.datei_ungueltig", pfad=path, grund="not a mapping")
        )
    items = data.get("paraphrasen")
    if not isinstance(items, list) or not items:
        raise KodiakError(
            t(
                "error.stability.datei_ungueltig",
                pfad=path,
                grund="missing or empty 'paraphrasen' list",
            )
        )
    return [str(p) for p in items]


# --------------------------------------------------------------------------- #
# Alpha across variants
# --------------------------------------------------------------------------- #
def _encode(value: object, typ: str, cat_index: dict[str, int] | None) -> float:
    """Encode a stored TEXT value into the numeric form krippendorff needs.

    Mirrors :func:`kodiak.reliability.build_matrix`'s coercion (ordinal → float,
    nominal → category index in codebook order). Values are always allowed
    categories here (only ``valid=1`` codings are read), so the lookup is safe.
    """
    if typ == "ordinal":
        return float(int(value))  # type: ignore[arg-type]
    assert cat_index is not None
    return float(cat_index[str(value)])


def _compute_variant_alphas(
    db: Database,
    codebuch: Codebuch,
    varianten_meta: list[dict],
    sample_set: set[int],
) -> dict[str, dict[str, dict]]:
    """Alpha across prompt variants, per model × variable.

    The "coders" of the reliability computation are the prompt variants; the
    units are the subsample segments. Models are identified by the coder *name*
    that actually produced the codings (matching how the reports label coders),
    so the ``force_mock`` coder renaming is handled transparently. ``alpha`` is
    ``None`` for every degenerate case (mirrors :func:`krippendorff_alpha`).
    """
    pv_ids = [int(v["prompt_version_id"]) for v in varianten_meta]
    result: dict[str, dict[str, dict]] = {}

    for var in codebuch.variablen:
        categories = var.erlaubte_werte_str() if var.typ == "nominal" else None
        cat_index = (
            {c: i for i, c in enumerate(categories)} if categories is not None else None
        )
        # For each variant: coder_name -> {segment_id: numeric value}.
        variant_maps: list[dict[str, dict[int, float]]] = []
        model_names: set[str] = set()
        for pv_id in pv_ids:
            rows = db.codings_for_reliability(
                prompt_version_id=pv_id,
                variable=var.name,
                coder_types=["llm"],
                segment_ids=sample_set,
            )
            vmap: dict[str, dict[int, float]] = defaultdict(dict)
            for r in rows:
                name = r["coder_name"]
                vmap[name][int(r["segment_id"])] = _encode(
                    r["value"], var.typ, cat_index
                )
                model_names.add(name)
            variant_maps.append(vmap)

        for name in sorted(model_names):
            # Units = segments this model rated in at least one variant (mirrors
            # build_matrix's "units seen"); columns follow that sorted order.
            units = sorted({sid for vm in variant_maps for sid in vm.get(name, {})})
            col_of = {sid: i for i, sid in enumerate(units)}
            matrix = np.full((len(variant_maps), len(units)), np.nan, dtype=float)
            n_with_data = 0
            for row_i, vm in enumerate(variant_maps):
                col = vm.get(name, {})
                if col:
                    n_with_data += 1
                for sid, val in col.items():
                    matrix[row_i, col_of[sid]] = val
            result.setdefault(name, {})[var.name] = {
                "alpha": krippendorff_alpha(matrix, var.typ),
                "n_units": len(units),
                "n_varianten": n_with_data,
                "messniveau": var.typ,
            }
    return result


# --------------------------------------------------------------------------- #
# Run flow
# --------------------------------------------------------------------------- #
def run_stability(
    db: Database,
    config: Config,
    codebuch: Codebuch,
    *,
    codebuch_raw: str,
    env: Mapping[str, str],
    project_dir: Path,
    ergebnisse: Path,
    n: int | None = None,
    force_mock: bool = False,
    nur_erzeugen: bool = False,
    progress: Callable[[CodingProgress], None] | None = None,
    log_dir: Path | None = None,
    seed: int = STABILITY_SEED,
) -> StabilityRunResult:
    """Run the prompt-stability diagnostic (plan §8.9); write ``stabilitaet.json``.

    Steps: load or generate + save the paraphrase file (validating every text);
    with ``nur_erzeugen`` stop there. Otherwise draw a deterministic random
    subsample of ``n`` (or ``config.stabilitaet.subsample_n``) segments — only
    relevant segments when the relevance filter is active — code it once with
    every variant (original + paraphrases, resume-safe via distinct prompt
    versions) and compute alpha across the variants per model × variable. The
    ``kostenlimit_eur`` runtime stop applies unchanged inside ``run_coding``.

    Raises :class:`KonfigurationsFehler` when no model is active (during
    generation) and :class:`KodiakError` (``error.stability.keine_segmente``) when
    there is nothing to sample.
    """
    project_dir = Path(project_dir)
    ergebnisse = Path(ergebnisse)
    para_path = project_dir / PARAPHRASE_FILENAME
    warnings: list[str] = []

    # --- 1. paraphrases: load or generate, then validate every text. --------- #
    if para_path.exists():
        paraphrasen = load_paraphrases(para_path)
        generated = False
    else:
        paraphrasen, erzeugt_von = generate_paraphrases(
            config, codebuch, env=env, force_mock=force_mock
        )
        save_paraphrases(para_path, paraphrasen, erzeugt_von=erzeugt_von)
        generated = True
    for i, text in enumerate(paraphrasen, start=1):
        _validate_paraphrase(text, i)

    if nur_erzeugen:
        return StabilityRunResult(
            json_path=None,
            paraphrase_path=para_path,
            generated=generated,
            n_segments=0,
            varianten=[],
            alphas={},
            warnings=warnings,
        )

    # --- 2. sample: deterministic subsample of (relevant) segments. ---------- #
    only_relevant = config.relevanzfilter.aktiv
    ids = [int(s["id"]) for s in db.iter_segments(only_relevant=only_relevant)]
    if not ids:
        raise KodiakError(t("error.stability.keine_segmente"))
    target = n if n is not None else config.stabilitaet.subsample_n
    sample = random.Random(seed).sample(ids, min(target, len(ids)))
    sample_set = set(sample)

    # --- 3. variants: original + each paraphrase, coded on the sample. ------- #
    variants: list[tuple[str, str | None]] = [("Original", None)]
    for i, text in enumerate(paraphrasen, start=1):
        variants.append((f"Paraphrase {i}", text))

    varianten_meta: list[dict] = []
    for label, template in variants:
        template_text = render_template_text() if template is None else template
        pv_hash = prompt_version_hash(template_text, codebuch_raw)
        pv_id = db.get_or_create_prompt_version(
            hash=pv_hash, template_text=template_text, codebook_yaml=codebuch_raw
        )
        run_coding(
            db,
            config,
            codebuch,
            prompt_version_id=pv_id,
            env=env,
            progress=progress,
            force_mock=force_mock,
            segment_ids=sample_set,
            log_dir=log_dir,
            system_template=template,  # None -> the fixed skeleton (Original)
        )
        varianten_meta.append(
            {"label": label, "hash": pv_hash, "prompt_version_id": pv_id}
        )

    # --- 4. alpha across variants per model × variable. ---------------------- #
    alphas = _compute_variant_alphas(db, codebuch, varianten_meta, sample_set)

    # --- 5. write ergebnisse/stabilitaet.json. ------------------------------- #
    payload = {
        "erzeugt_am": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "n_segmente": len(sample),
        "segment_ids": sorted(sample),
        "n_paraphrasen": len(paraphrasen),
        "varianten": varianten_meta,
        "paraphrasen_datei": PARAPHRASE_FILENAME,
        "modelle": alphas,
        "warnungen": warnings,
    }
    ergebnisse.mkdir(parents=True, exist_ok=True)
    json_path = ergebnisse / "stabilitaet.json"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return StabilityRunResult(
        json_path=json_path,
        paraphrase_path=para_path,
        generated=generated,
        n_segments=len(sample),
        varianten=varianten_meta,
        alphas=alphas,
        warnings=warnings,
    )
