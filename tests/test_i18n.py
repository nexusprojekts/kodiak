"""Tests for the i18n catalog and translation API (M2_CONTRACT §7, bullet 1)."""

from __future__ import annotations

import re

import pytest

from kodiak import i18n

# Matches str.format placeholders like {name} / {n_docs}; format specs are not
# present in the catalog (callers pre-format numbers).
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


@pytest.fixture(autouse=True)
def _reset_language():
    """Every test starts and ends in the default language (EN)."""
    i18n.set_language(i18n.DEFAULT_LANGUAGE)
    yield
    i18n.set_language(i18n.DEFAULT_LANGUAGE)


def test_default_and_supported_languages():
    assert i18n.DEFAULT_LANGUAGE == "en"
    assert i18n.SUPPORTED_LANGUAGES == ("en", "de")


def test_every_entry_has_non_empty_en_and_de():
    for key, entry in i18n.CATALOG.items():
        assert set(entry) >= {"en", "de"}, f"{key} is missing a language"
        assert entry["en"].strip(), f"{key} has an empty en text"
        assert entry["de"].strip(), f"{key} has an empty de text"


def test_placeholder_parity_between_en_and_de():
    for key, entry in i18n.CATALOG.items():
        en_fields = set(_PLACEHOLDER.findall(entry["en"]))
        de_fields = set(_PLACEHOLDER.findall(entry["de"]))
        assert en_fields == de_fields, (
            f"{key}: placeholder mismatch en={en_fields} de={de_fields}"
        )


def test_unknown_key_returns_sentinel():
    assert i18n.t("does.not.exist") == "⟪does.not.exist⟫"
    # Params are ignored for unknown keys and never raise.
    assert i18n.t("does.not.exist", foo="bar") == "⟪does.not.exist⟫"


def test_en_fallback_when_de_entry_missing():
    key = "test.__fallback_only__"
    i18n.CATALOG[key] = {"en": "Only English"}
    try:
        i18n.set_language("de")
        assert i18n.t(key) == "Only English"
    finally:
        del i18n.CATALOG[key]


def test_set_language_invalid_falls_back_to_en():
    i18n.set_language("de")
    i18n.set_language("fr")
    assert i18n.get_language() == "en"
    i18n.set_language("de")
    i18n.set_language(None)  # type: ignore[arg-type]
    assert i18n.get_language() == "en"


def test_get_language_round_trip():
    i18n.set_language("de")
    assert i18n.get_language() == "de"
    i18n.set_language("en")
    assert i18n.get_language() == "en"


def test_formatting_with_params():
    i18n.set_language("en")
    assert i18n.t("ui.common.error_prefix", message="boom") == "Error: boom"
    i18n.set_language("de")
    assert i18n.t("ui.common.error_prefix", message="boom") == "Fehler: boom"


def test_language_selects_correct_text():
    i18n.set_language("en")
    assert i18n.t("ui.common.back") == "Back"
    i18n.set_language("de")
    assert i18n.t("ui.common.back") == "Zurück"


def test_prescribed_coding_keys_exist():
    for key in (
        "error.coding.key_missing",
        "error.coding.ollama_unreachable",
        "error.coding.llm_call_failed",
    ):
        assert key in i18n.CATALOG, f"prescribed key {key} missing"


def test_spot_check_ui_keys_exist():
    for key in (
        "ui.common.back",
        "ui.wizard.step5.test_ok",
        "ui.dashboard.card_analyze.alpha_undefined",
        "error.config.importer_missing",
        "error.project.exists",
        "ui.dashboard.card_code.last_run",
    ):
        assert key in i18n.CATALOG, f"expected key {key} missing"


def test_m3_new_prefixes_present():
    """Every new M3 catalog neighbourhood (M3_CONTRACT §9) contributes keys.

    The generic EN/DE-parity and placeholder-parity invariants above already
    validate the new entries automatically; this only guards against a whole
    prefix going missing.
    """
    for prefix in (
        "ui.review.",
        "ui.pilot.",
        "ui.results.",
        "ui.pages.",
        "report.",
        "cli.pilot.",
        "cli.analyze.confusion",
        "workflow.review.",
        "workflow.pilot.",
        "error.workflow.",
    ):
        assert any(k.startswith(prefix) for k in i18n.CATALOG), (
            f"no catalog key starts with {prefix!r}"
        )


def test_m3_spot_check_keys_exist():
    for key in (
        "error.db.notiz_typ",
        "error.config.stichprobe_min_n",
        "error.workflow.keine_pruefliste",
        "workflow.review.warn_small_cells",
        "workflow.analyze.warn_few_humans",
        "workflow.pilot.order_skipped",
        "cli.args.pilot",
        "cli.pilot.order_zeile",
        "cli.analyze.confusion_zeile",
        "report.titel_reliabilitaet",
        "report.block.hinweis_konsistenz",
        "report.spalte.precision",
        "ui.pages.review",
        "ui.review.warn_blind",
        "ui.pilot.order_help",
        "ui.results.download",
        "ui.wizard.step6.min_n",
        "ui.wizard.step4.mehrfach_titel",
        "ui.wizard.step4.mehrfach_erzeugt",
    ):
        assert key in i18n.CATALOG, f"expected M3 key {key} missing"


def test_m4_new_keys_present_and_resolve_both_languages():
    """A representative sample of the M4_CONTRACT §9 keys resolves in EN and DE.

    The generic EN/DE-parity and placeholder-parity invariants above validate
    the full set automatically; this spot-checks presence and non-emptiness.
    """
    keys = (
        "error.config.gefiltert_prozent",
        "error.config.gefiltert_min_n",
        "error.config.variable_name_reserved",
        "error.filter.nicht_aktiv",
        "error.filter.provider",
        "cli.filter.done",
        "cli.args.filter_alle",
        "error.coding.filter_ausstehend",
        "error.coding.keine_relevanten",
        "error.importers.btp.keine_dateien",
        "ui.review.relevanz_frage",
        "ui.dashboard.card_filter.status",
        "ui.wizard.step6.gefiltert_prozent",
        "cli.analyze.fn_quote",
        "report.fn_titel",
        "report.fn_schaetzung",
        "report.methode.titel",
        "report.methode.rel_hinweis",
        "ui.results.zeitreihe",
        "ui.results.methodenbericht",
        "workflow.analyze.warn_undatiert",
        "error.aggregate.reihe_format",
    )
    for key in keys:
        assert key in i18n.CATALOG, f"missing M4 key {key}"
        for lang in ("en", "de"):
            i18n.set_language(lang)
            assert i18n.CATALOG[key][lang].strip(), f"{key} empty in {lang}"


def test_m4_invalid_stratum_lists_gefiltert():
    entry = i18n.CATALOG["cli.review.invalid_stratum"]
    assert "gefiltert" in entry["en"]
    assert "gefiltert" in entry["de"]
