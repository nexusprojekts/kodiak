"""M5 hardening audit (WP-G): fills the few genuinely uncovered edge cases.

The plan-§11 requirements are almost entirely covered by existing modules:

* Krippendorff alpha vs. published reference values -> ``test_reliability.py``
  (canonical 3x15 matrix, nominal 0.6913…, interval 0.8108…).
* Quote/beleg normalization -> ``test_coding.py`` (whitespace, typographic
  quotes, casefold, NFC, soft-hyphen/zero-width strips, ellipsis order, ß).
* Importer fixtures incl. real-structured Bundestag XML -> ``test_bundestag_
  opendata.py`` (fictional content, faithful ``dbtplenarprotokoll`` DTD);
  txt/docx -> ``test_txt_folder.py`` / ``test_docx_folder.py``.
* Config error messages -> ``test_config.py``; confusion/P/R/F1 hand cases,
  ``stichprobe_min_n`` / ``gefiltert`` sampling and Wilson-CI false-negative
  math -> ``test_reliability.py`` / ``test_workflow.py``; ``notizen`` table ->
  ``test_db.py``; Parquet round-trip (umlauts + ``None``) -> ``test_export.py`` /
  ``test_aggregate.py``; the mock-LLM Import->Export E2E incl. resume ->
  ``test_integration.py``. The prompt-stability module is covered by WP-B1
  (``test_stability.py``).

Two invariants had no direct coverage and are added here:

1. **i18n catalog format-safety.** ``test_i18n.py`` checks EN/DE *placeholder
   set parity* but never actually renders every entry, so a malformed brace —
   a real footgun for the new doubled-brace M5 keys (``{{kontext}}`` etc.) —
   would only crash at runtime, because ``t()`` always runs ``str.format``.
2. **Syntactically invalid ``datum_regex``.** ``test_txt_folder.py`` covers the
   *missing named groups* branch; the sibling ``re.error`` branch in
   ``folder_utils._compile_date_regex`` (a user typo in the config regex) had
   no test.
"""

from __future__ import annotations

import string
from pathlib import Path

import pytest

from kodiak import i18n
from kodiak.i18n import t
from kodiak.importers.base import ImportFehler
from kodiak.importers.txt_folder import TxtFolderImporter

_FORMATTER = string.Formatter()


def _field_names(text: str) -> set[str]:
    """Real ``str.format`` field names in *text* (``{{`` / ``}}`` are literals).

    ``string.Formatter().parse`` itself raises ``ValueError`` on a malformed
    brace (a lone ``{`` or ``}``), which is exactly the failure mode we want to
    surface before ``t()`` is ever called with that key at runtime.
    """
    return {field for _lit, field, _spec, _conv in _FORMATTER.parse(text) if field}


# --------------------------------------------------------------------------- #
# 1. i18n catalog format-safety (complements test_i18n placeholder parity)
# --------------------------------------------------------------------------- #
def test_i18n_every_catalog_entry_formats_without_error():
    """Every catalog entry, in both languages, must survive ``t()``.

    ``t()`` unconditionally applies ``str.format(**params)`` (M5_CONTRACT §0.3),
    so any unescaped ``{...}`` that is not a supplied placeholder — or any lone
    brace — is a latent crash. Parsing with :class:`string.Formatter` catches
    malformed braces; feeding back the discovered field names catches
    placeholders that ``str.format`` cannot resolve.
    """
    failures: list[str] = []
    for key, entry in i18n.CATALOG.items():
        for lang in ("en", "de"):
            text = entry.get(lang)
            if text is None:  # EN-only entries fall back; nothing to render here.
                continue
            i18n.set_language(lang)
            try:
                fields = _field_names(text)
            except ValueError as exc:  # malformed brace in the catalog text
                failures.append(f"{key}[{lang}]: unparseable ({exc})")
                continue
            try:
                i18n.t(key, **{name: "x" for name in fields})
            except Exception as exc:  # noqa: BLE001 — report, don't mask
                failures.append(f"{key}[{lang}]: format failed ({exc!r})")
    assert not failures, "i18n entries that do not render:\n" + "\n".join(failures)


def test_i18n_doubled_brace_keys_render_literal_placeholders():
    """The new stability keys must emit *literal* ``{kontext}`` etc., not crash.

    These are the ``{{…}}``-escaped M5 keys (M5_CONTRACT §7). The parity test
    treats their inner names as shared placeholders, so it never verifies the
    escaping actually collapses to single braces on render.
    """
    i18n.set_language("en")
    msg = i18n.t("error.stability.paraphrase_ungueltig", index=3)
    for placeholder in ("{kontext}", "{codebuch}", "{schema}"):
        assert placeholder in msg
        assert placeholder + placeholder[0] not in msg  # no stray double brace
    assert "3" in msg  # the real {index} placeholder was substituted

    hint = i18n.t("ui.advanced.stab_edit_hint")
    assert "{kontext}" in hint and "{{" not in hint

    # DE side renders too (regression guard for both languages).
    i18n.set_language("de")
    msg_de = i18n.t("error.stability.paraphrase_ungueltig", index=7)
    assert "{kontext}" in msg_de and "7" in msg_de


# --------------------------------------------------------------------------- #
# 2. Folder importer: syntactically invalid datum_regex -> ImportFehler
# --------------------------------------------------------------------------- #
def test_datum_regex_syntactically_invalid_raises_importfehler(tmp_path: Path):
    """A malformed ``datum_regex`` (unbalanced group) must become an
    :class:`ImportFehler`, not a raw ``re.error``.

    ``test_txt_folder`` covers the *missing named groups* branch of
    ``folder_utils._compile_date_regex``; this exercises the sibling
    ``re.error`` branch (a user typo in the config regex), asserting the same
    understandable ``regex_ungueltig`` message.
    """
    (tmp_path / "a.txt").write_text("Inhalt", encoding="utf-8")
    # Named groups are present, but the pattern is unbalanced (missing ')'),
    # so re.compile fails before the group check runs.
    bad = r"(?P<jahr>\d{4})-(?P<monat>\d{2})-(?P<tag>\d{2}"
    with pytest.raises(ImportFehler) as exc:
        list(
            TxtFolderImporter().load(
                {"ordner": str(tmp_path), "datum_regex": bad},
                project_dir=tmp_path,
            )
        )
    assert str(exc.value) == t("error.folder_import.regex_ungueltig", regex=bad)
