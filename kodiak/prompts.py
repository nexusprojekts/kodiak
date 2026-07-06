"""Prompt building from the codebook and prompt versioning (hash).

This module turns a validated :class:`~kodiak.config.Codebuch` into the
system/user messages sent to every coder model, and provides the stable
prompt-version hash used as the resume key in the database.

The system prompt is assembled from a fixed skeleton (:data:`SYSTEM_TEMPLATE`)
with three slots (``kontext``/``codebuch``/``schema``) filled from the codebook.
The user prompt wraps the segment text between the load-bearing
:data:`SEGMENT_MARKER_START` / :data:`SEGMENT_MARKER_END` markers so that the
MockLLM (and any debugging tooling) can recover the exact segment.

Prompt-version hashing hashes the raw skeleton plus the *verbatim* codebook YAML
text (never a re-serialized dict, which would reorder keys and break resume);
see docs/dev/M1_CONTRACT.md §1.6 and PROJEKTPLAN.md §8.4.

All identifiers/docstrings are English; the emitted prompt text is German
because it is user-facing model input.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from kodiak.config import Codebuch, Kategorie, Variable


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass
class Prompt:
    """A pair of chat messages (system instructions + user task)."""

    system: str
    user: str


# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
SEGMENT_MARKER_START = "=== SEGMENT START ==="
SEGMENT_MARKER_END = "=== SEGMENT ENDE ==="

# Fixed skeleton for the system prompt. The three slots are filled by
# ``build_system_prompt``. Kept as a module constant so its raw text feeds the
# prompt-version hash (``render_template_text``).
SYSTEM_TEMPLATE = """\
Du bist ein Codierer in einer wissenschaftlichen Inhaltsanalyse. Deine Aufgabe \
ist es, ein einzelnes Textsegment anhand des folgenden Codebuchs zu codieren. \
Codiere ausschließlich auf Grundlage des Segmenttextes und halte dich exakt an \
die vorgegebenen Kategorien.

KONTEXT DER UNTERSUCHUNG
{kontext}

CODEBUCH
{codebuch}

REGELN
- Codiere jede der oben genannten Variablen genau einmal.
- Wähle für jede Variable ausschließlich einen der ausdrücklich erlaubten \
Werte.
- Belege jede Codierung mit mindestens einem wörtlichen Zitat, das exakt \
(Zeichen für Zeichen) im Segment vorkommt. Erfinde keine Zitate und zitiere \
nichts außerhalb des Segments.
- Halte die Begründung auf höchstens zwei Sätze knapp.
- Antworte ausschließlich mit einem einzigen JSON-Objekt und ohne weiteren \
Text.

AUSGABEFORMAT (JSON)
{schema}\
"""

# Description of the forced JSON output contract (German keys, matches §8.4).
_SCHEMA_DESCRIPTION = """\
{
  "codierungen": [
    {
      "variable": "<Name der Variable>",
      "wert": <erlaubter Wert (Zahl oder Zeichenkette)>,
      "belege": ["wörtliches Zitat aus dem Segment"],
      "begruendung": "höchstens 2 Sätze"
    }
  ]
}\
"""


# --------------------------------------------------------------------------- #
# Codebook rendering
# --------------------------------------------------------------------------- #
def _render_kategorie(kategorie: Kategorie) -> str:
    """Render one category block (value, label, definition, abgrenzung, examples)."""
    lines = [f"    - Wert {kategorie.wert}: {kategorie.label}"]
    if kategorie.definition:
        lines.append(f"      Definition: {kategorie.definition}")
    if kategorie.abgrenzung:
        lines.append(f"      Abgrenzung: {kategorie.abgrenzung}")
    if kategorie.beispiele.positiv:
        beispiele = "; ".join(kategorie.beispiele.positiv)
        lines.append(f"      Beispiele (zutreffend): {beispiele}")
    if kategorie.beispiele.negativ:
        beispiele = "; ".join(kategorie.beispiele.negativ)
        lines.append(f"      Beispiele (nicht zutreffend): {beispiele}")
    return "\n".join(lines)


def _render_variable(variable: Variable) -> str:
    """Render one variable block (name, type, description, all categories)."""
    typ_label = "ordinal (geordnete Skala)" if variable.typ == "ordinal" else "nominal (Kategorien)"
    lines = [f"Variable '{variable.name}' ({typ_label}):"]
    if variable.beschreibung:
        lines.append(f"  Beschreibung: {variable.beschreibung}")
    erlaubt = ", ".join(variable.erlaubte_werte_str())
    lines.append(f"  Erlaubte Werte: {erlaubt}")
    lines.append("  Kategorien:")
    for kategorie in variable.kategorien:
        lines.append(_render_kategorie(kategorie))
    return "\n".join(lines)


def _render_codebuch(codebuch: Codebuch) -> str:
    """Render every variable of the codebook into one text block."""
    return "\n\n".join(_render_variable(v) for v in codebuch.variablen)


# --------------------------------------------------------------------------- #
# Prompt building
# --------------------------------------------------------------------------- #
def build_system_prompt(codebuch: Codebuch, *, template: str | None = None) -> str:
    """Assemble the system prompt from the skeleton and the codebook.

    ``template`` defaults to :data:`SYSTEM_TEMPLATE`; the prompt-stability module
    (plan §8.9) passes a paraphrased scaffold with the same three format slots
    (``{kontext}``/``{codebuch}``/``{schema}``). The filled-in content is
    identical either way — only the surrounding prose differs.
    """
    scaffold = SYSTEM_TEMPLATE if template is None else template
    kontext = codebuch.kontext.strip() or "(kein zusätzlicher Kontext angegeben)"
    return scaffold.format(
        kontext=kontext,
        codebuch=_render_codebuch(codebuch),
        schema=_SCHEMA_DESCRIPTION,
    )


def build_user_prompt(
    segment_text: str,
    *,
    titel: str | None = None,
    datum: str | None = None,
    dokument_kontext: bool = False,
    umgebung: str | None = None,
) -> str:
    """Build the user prompt wrapping the segment between the segment markers.

    When ``dokument_kontext`` is set, a document header (title/date) and an
    optional surrounding-context block (``umgebung``) are prepended so the model
    can read them, but the instructions still restrict quoting to the text
    between the segment markers.
    """
    parts: list[str] = []

    if dokument_kontext:
        header: list[str] = []
        if titel:
            header.append(f"Titel: {titel}")
        if datum:
            header.append(f"Datum: {datum}")
        if header:
            parts.append("DOKUMENTKONTEXT\n" + "\n".join(header))
        if umgebung:
            parts.append("UMGEBUNG (nur zur Orientierung, nicht zitieren):\n" + umgebung)

    parts.append(
        "Codiere das folgende Segment. Zitiere ausschließlich Text, der zwischen "
        "den Markierungen steht."
    )
    parts.append(f"{SEGMENT_MARKER_START}\n{segment_text}\n{SEGMENT_MARKER_END}")
    parts.append(
        "Gib jetzt das JSON-Objekt im oben beschriebenen Format aus – ohne "
        "weiteren Text."
    )
    return "\n\n".join(parts)


def build_prompt(
    codebuch: Codebuch,
    segment_text: str,
    *,
    dokument_kontext: bool = False,
    titel: str | None = None,
    datum: str | None = None,
    umgebung: str | None = None,
    template: str | None = None,
) -> Prompt:
    """Build the full system+user :class:`Prompt` for one segment.

    ``template`` is forwarded to :func:`build_system_prompt` (default skeleton
    when ``None``); the user prompt is unaffected.
    """
    return Prompt(
        system=build_system_prompt(codebuch, template=template),
        user=build_user_prompt(
            segment_text,
            titel=titel,
            datum=datum,
            dokument_kontext=dokument_kontext,
            umgebung=umgebung,
        ),
    )


# --------------------------------------------------------------------------- #
# Response format + versioning
# --------------------------------------------------------------------------- #
def response_format() -> dict:
    """Return the OpenAI-compatible response-format hint (forced JSON object)."""
    return {"type": "json_object"}


def render_template_text() -> str:
    """Return the raw system-prompt skeleton (no codebook filled in).

    This is the ``template_text`` half of the prompt-version hash and is stored
    verbatim in the ``prompt_versions`` table.
    """
    return SYSTEM_TEMPLATE


def prompt_version_hash(template_text: str, codebook_yaml: str) -> str:
    """Hash the skeleton plus the raw codebook YAML into a stable version id.

    The two parts are joined by a fixed separator so that unrelated changes on
    either side cannot collide. Returns a 64-character hex SHA-256 digest.
    """
    payload = template_text + "\n---\n" + codebook_yaml
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
