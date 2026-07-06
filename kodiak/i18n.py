"""Lightweight EN/DE catalog for all user-facing texts. No external deps."""

from __future__ import annotations

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "de")

# Module-level current language. Reads are lock-free: worker threads only ever
# read this value, the main thread is the sole writer (see M2_CONTRACT §1).
_current_language: str = DEFAULT_LANGUAGE


# ---------------------------------------------------------------------------
# Catalog
#
# One key per distinct user-facing string. Keys follow the naming scheme
# ``ui.<page>.<slug>`` / ``cli.<command>.<slug>`` / ``cli.args.<slug>`` /
# ``error.<module>.<slug>``. English is the reference language; German is a
# fully maintained second language. Placeholders are ``str.format`` named
# fields; the set of placeholders is identical between ``en`` and ``de`` for
# every key (enforced by tests/test_i18n.py).
# ---------------------------------------------------------------------------
CATALOG: dict[str, dict[str, str]] = {
    # =====================================================================
    # GROUP A — UI copy (M2_CONTRACT §6, verbatim)
    # =====================================================================

    # --- §6.1 ui.common.* -------------------------------------------------
    "ui.common.back": {"en": "Back", "de": "Zurück"},
    "ui.common.next": {"en": "Next", "de": "Weiter"},
    "ui.common.save": {"en": "Save", "de": "Speichern"},
    "ui.common.saved": {"en": "Saved.", "de": "Gespeichert."},
    "ui.common.add": {"en": "Add", "de": "Hinzufügen"},
    "ui.common.remove": {"en": "Remove", "de": "Entfernen"},
    "ui.common.refresh": {"en": "Refresh", "de": "Aktualisieren"},
    "ui.common.active": {"en": "Active", "de": "Aktiv"},
    "ui.common.none_option": {"en": "— none —", "de": "— keine —"},
    "ui.common.language": {"en": "Language", "de": "Sprache"},
    "ui.common.lang_en": {"en": "English", "de": "English"},
    "ui.common.lang_de": {"en": "Deutsch", "de": "Deutsch"},
    "ui.common.error_prefix": {"en": "Error: {message}", "de": "Fehler: {message}"},

    # --- §6.2 ui.sidebar.* ------------------------------------------------
    "ui.sidebar.project": {"en": "Project", "de": "Projekt"},
    "ui.sidebar.new_project": {"en": "＋ New project…", "de": "＋ Neues Projekt…"},
    "ui.sidebar.nav_dashboard": {"en": "Dashboard", "de": "Dashboard"},
    "ui.sidebar.nav_wizard": {"en": "Setup wizard", "de": "Einrichtungs-Assistent"},
    "ui.sidebar.nav_settings": {"en": "Settings", "de": "Einstellungen"},

    # --- §6.3 ui.landing.* ------------------------------------------------
    "ui.landing.title": {"en": "Welcome to kodiak", "de": "Willkommen bei kodiak"},
    "ui.landing.intro": {
        "en": (
            "kodiak codes large text corpora with several LLMs in parallel, "
            "following your codebook. Every coding is validated against literal "
            "quotes, and intercoder reliability (Krippendorff's alpha) is computed "
            "automatically. Create a project to get started."
        ),
        "de": (
            "kodiak codiert große Textkorpora mit mehreren LLMs parallel nach "
            "deinem Codebuch. Jede Codierung wird gegen wörtliche Belegstellen "
            "validiert, die Intercoder-Reliabilität (Krippendorffs Alpha) wird "
            "automatisch berechnet. Lege ein Projekt an, um zu starten."
        ),
    },

    # --- §6.4 ui.wizard.* (top level) -------------------------------------
    "ui.wizard.title": {"en": "Setup wizard", "de": "Einrichtungs-Assistent"},
    "ui.wizard.progress": {
        "en": "Step {n} of {total}: {title}",
        "de": "Schritt {n} von {total}: {title}",
    },
    "ui.wizard.resumable": {
        "en": "You can leave the wizard at any time — progress is saved per step.",
        "de": "Du kannst den Assistenten jederzeit verlassen — der Fortschritt wird pro Schritt gespeichert.",
    },
    "ui.wizard.save_next": {"en": "Save & continue", "de": "Speichern & weiter"},

    # --- §6.5 ui.wizard.step1.* (Projekt) ---------------------------------
    "ui.wizard.step1.title": {"en": "Project", "de": "Projekt"},
    "ui.wizard.step1.name": {"en": "Project name", "de": "Projektname"},
    "ui.wizard.step1.name_help": {
        "en": "Folder-safe name: letters, digits, hyphens, underscores.",
        "de": "Ordner-tauglicher Name: Buchstaben, Ziffern, Binde- und Unterstriche.",
    },
    "ui.wizard.step1.beschreibung": {
        "en": "Description (optional)",
        "de": "Beschreibung (optional)",
    },
    "ui.wizard.step1.create": {"en": "Create project", "de": "Projekt anlegen"},
    "ui.wizard.step1.created": {
        "en": "Project created at {path}.",
        "de": "Projekt angelegt unter {path}.",
    },
    "ui.wizard.step1.err_invalid_name": {
        "en": "Invalid project name: use letters, digits, hyphens or underscores.",
        "de": "Ungültiger Projektname: nur Buchstaben, Ziffern, Binde- oder Unterstriche.",
    },
    "ui.wizard.step1.err_exists": {
        "en": "A project named {name} already exists.",
        "de": "Ein Projekt namens {name} existiert bereits.",
    },

    # --- §6.6 ui.wizard.step2.* (Datenquelle) -----------------------------
    "ui.wizard.step2.title": {"en": "Data source", "de": "Datenquelle"},
    "ui.wizard.step2.importer": {"en": "Importer", "de": "Importer"},
    "ui.wizard.step2.importer_generic_csv": {
        "en": "CSV file — one row per document",
        "de": "CSV-Datei — eine Zeile = ein Dokument",
    },
    "ui.wizard.step2.upload": {
        "en": "Upload a file (stored in daten/eingang/)",
        "de": "Datei hochladen (wird in daten/eingang/ abgelegt)",
    },
    "ui.wizard.step2.uploaded": {"en": "Saved: {name}", "de": "Gespeichert: {name}"},
    "ui.wizard.step2.files_found": {
        "en": "Files in daten/eingang/:",
        "de": "Dateien in daten/eingang/:",
    },
    "ui.wizard.step2.no_files": {
        "en": "No files yet. Upload one or copy it into {path}.",
        "de": "Noch keine Dateien. Lade eine hoch oder kopiere sie nach {path}.",
    },
    "ui.wizard.step2.datei": {"en": "CSV file", "de": "CSV-Datei"},
    "ui.wizard.step2.mapping_header": {"en": "Column mapping", "de": "Spalten-Zuordnung"},
    "ui.wizard.step2.col_id": {"en": "ID column", "de": "ID-Spalte"},
    "ui.wizard.step2.col_text": {"en": "Text column", "de": "Text-Spalte"},
    "ui.wizard.step2.col_datum": {
        "en": "Date column (optional)",
        "de": "Datums-Spalte (optional)",
    },
    "ui.wizard.step2.col_meta": {"en": "Metadata columns", "de": "Metadaten-Spalten"},
    "ui.wizard.step2.test_import": {
        "en": "Test import (10 documents)",
        "de": "Testimport (10 Dokumente)",
    },
    "ui.wizard.step2.test_import_result": {
        "en": "{n} document(s) read. Preview:",
        "de": "{n} Dokument(e) gelesen. Vorschau:",
    },
    "ui.wizard.step2.test_import_empty": {
        "en": "No documents could be read — check file and mapping.",
        "de": "Keine Dokumente lesbar — Datei und Zuordnung prüfen.",
    },

    # --- §6.7 ui.wizard.step3.* (Segmentierung & Filter) ------------------
    "ui.wizard.step3.title": {
        "en": "Segmentation & filter",
        "de": "Segmentierung & Filter",
    },
    "ui.wizard.step3.strategie": {
        "en": "Segmentation strategy",
        "de": "Segmentierungsstrategie",
    },
    "ui.wizard.step3.strat_ganzer_text": {
        "en": "whole document = one segment",
        "de": "ganzes Dokument = ein Segment",
    },
    "ui.wizard.step3.strat_absaetze": {
        "en": "split at paragraph breaks (short segments merged)",
        "de": "an Absatzgrenzen trennen (kurze Segmente werden gemergt)",
    },
    "ui.wizard.step3.strat_regex": {
        "en": "custom split pattern (regular expression)",
        "de": "eigenes Trennmuster (regulärer Ausdruck)",
    },
    "ui.wizard.step3.strat_zusammenhaengend_v2": {
        "en": "merge related paragraphs — available from v2",
        "de": "zusammenhängende Absätze mergen — verfügbar ab v2",
    },
    "ui.wizard.step3.min_zeichen": {
        "en": "Minimum segment length (characters)",
        "de": "Minimale Segmentlänge (Zeichen)",
    },
    "ui.wizard.step3.regex": {
        "en": "Split pattern (regular expression)",
        "de": "Trennmuster (regulärer Ausdruck)",
    },
    "ui.wizard.step3.preview_header": {
        "en": "Preview on one document",
        "de": "Vorschau an einem Dokument",
    },
    "ui.wizard.step3.preview_doc": {"en": "Document", "de": "Dokument"},
    "ui.wizard.step3.preview_result": {"en": "{n} segment(s)", "de": "{n} Segment(e)"},
    "ui.wizard.step3.preview_unavailable": {
        "en": "Configure the data source first to preview segmentation.",
        "de": "Richte zuerst die Datenquelle ein, um die Segmentierung zu testen.",
    },
    "ui.wizard.step3.filter_header": {
        "en": "Relevance filter (optional)",
        "de": "Relevanzfilter (optional)",
    },
    "ui.wizard.step3.filter_aktiv": {
        "en": "Enable relevance filter",
        "de": "Relevanzfilter aktivieren",
    },
    "ui.wizard.step3.filter_info": {
        "en": (
            "Only segments deemed relevant are coded. The keyword pre-filter can be "
            "previewed below; LLM confirmation runs from milestone M4. When active, "
            "validation against a sample of discarded segments is mandatory (see "
            "methods documentation)."
        ),
        "de": (
            "Nur als relevant eingestufte Segmente werden codiert. Der "
            "Schlagwort-Vorfilter lässt sich unten testen; die LLM-Bestätigung läuft "
            "ab Milestone M4. Bei aktivem Filter ist die Validierung über eine "
            "Stichprobe verworfener Segmente verpflichtend (siehe Methodendokumentation)."
        ),
    },
    "ui.wizard.step3.methode": {"en": "Method", "de": "Methode"},
    "ui.wizard.step3.methode_schlagwoerter": {"en": "keywords", "de": "Schlagwörter"},
    "ui.wizard.step3.methode_llm": {"en": "LLM", "de": "LLM"},
    "ui.wizard.step3.methode_beides": {
        "en": "both (keyword pre-filter, LLM confirms)",
        "de": "beides (Schlagwort-Vorfilter, LLM bestätigt)",
    },
    "ui.wizard.step3.schlagwoerter": {
        "en": "Keywords (one per line)",
        "de": "Schlagwörter (eins pro Zeile)",
    },
    "ui.wizard.step3.filter_modell": {
        "en": "Model for LLM confirmation (name from the models step)",
        "de": "Modell für die LLM-Bestätigung (Name aus dem Modelle-Schritt)",
    },
    "ui.wizard.step3.keyword_preview": {
        "en": "Preview keyword hit rate",
        "de": "Trefferquote der Schlagwörter testen",
    },
    "ui.wizard.step3.keyword_result": {
        "en": "{hits} of {total} segment(s) match at least one keyword ({pct}%).",
        "de": "{hits} von {total} Segment(en) enthalten mindestens ein Schlagwort ({pct} %).",
    },

    # --- §6.8 ui.wizard.step4.* (Codebuch) --------------------------------
    "ui.wizard.step4.title": {"en": "Codebook", "de": "Codebuch"},
    "ui.wizard.step4.tab_editor": {"en": "Form editor", "de": "Formular-Editor"},
    "ui.wizard.step4.tab_yaml": {"en": "YAML", "de": "YAML"},
    "ui.wizard.step4.kontext": {
        "en": "Context for the models (background, research question, reference material)",
        "de": "Kontext für die Modelle (Hintergrund, Forschungsfrage, Referenzmaterial)",
    },
    "ui.wizard.step4.variables": {"en": "Variables", "de": "Variablen"},
    "ui.wizard.step4.add_variable": {"en": "Add variable", "de": "Variable hinzufügen"},
    "ui.wizard.step4.var_name": {"en": "Variable name", "de": "Variablenname"},
    "ui.wizard.step4.var_typ": {"en": "Type", "de": "Typ"},
    "ui.wizard.step4.var_beschreibung": {"en": "Description", "de": "Beschreibung"},
    "ui.wizard.step4.categories": {"en": "Categories", "de": "Kategorien"},
    "ui.wizard.step4.add_category": {"en": "Add category", "de": "Kategorie hinzufügen"},
    "ui.wizard.step4.cat_wert": {"en": "Value", "de": "Wert"},
    "ui.wizard.step4.cat_label": {"en": "Label", "de": "Label"},
    "ui.wizard.step4.cat_farbe": {"en": "Color", "de": "Farbe"},
    "ui.wizard.step4.cat_definition": {"en": "Definition", "de": "Definition"},
    "ui.wizard.step4.cat_abgrenzung": {"en": "Distinction rule", "de": "Abgrenzungsregel"},
    "ui.wizard.step4.beispiele_positiv": {
        "en": "Anchor examples — positive (one per line)",
        "de": "Ankerbeispiele — positiv (eins pro Zeile)",
    },
    "ui.wizard.step4.beispiele_negativ": {
        "en": "Negative examples with reason (one per line)",
        "de": "Negativbeispiele mit Begründung (eins pro Zeile)",
    },
    "ui.wizard.step4.quality_warning": {
        "en": (
            "Missing definitions, distinction rules or anchor examples: {details}. "
            "These are the quality backbone of a content-analysis codebook."
        ),
        "de": (
            "Fehlende Definitionen, Abgrenzungsregeln oder Ankerbeispiele: {details}. "
            "Sie sind das Qualitätsrückgrat eines inhaltsanalytischen Codebuchs."
        ),
    },
    "ui.wizard.step4.yaml_input": {
        "en": "codebuch.yaml content",
        "de": "Inhalt der codebuch.yaml",
    },
    "ui.wizard.step4.validate": {"en": "Validate", "de": "Prüfen"},
    "ui.wizard.step4.yaml_valid": {
        "en": "Codebook is valid: {n_vars} variable(s).",
        "de": "Codebuch ist gültig: {n_vars} Variable(n).",
    },
    "ui.wizard.step4.prompt_preview": {"en": "Prompt preview", "de": "Prompt-Vorschau"},
    "ui.wizard.step4.new_version_hint": {
        "en": (
            "Saving a changed codebook creates a new prompt version; existing codings "
            "are kept and marked as belonging to the older version."
        ),
        "de": (
            "Das Speichern eines geänderten Codebuchs erzeugt eine neue Prompt-Version; "
            "bestehende Codierungen bleiben erhalten und gehören zur älteren Version."
        ),
    },
    # M3 addition: multi-select helper (Mehrfachnennung, wizard step 4).
    "ui.wizard.step4.mehrfach_titel": {
        "en": "Multi-select helper (binary variables)",
        "de": "Mehrfachnennung (binäre Variablen)",
    },
    "ui.wizard.step4.mehrfach_help": {
        "en": (
            "Creates one binary yes/no variable per listed category — multiple "
            "labels per segment stay compatible with Krippendorff's alpha."
        ),
        "de": (
            "Erzeugt je gelistete Kategorie eine binäre Ja/Nein-Variable — "
            "Mehrfach-Labels pro Segment bleiben Alpha-tauglich."
        ),
    },
    "ui.wizard.step4.mehrfach_prefix": {
        "en": "Variable name prefix",
        "de": "Variablen-Präfix",
    },
    "ui.wizard.step4.mehrfach_kategorien": {
        "en": "Categories (one per line)",
        "de": "Kategorien (eine pro Zeile)",
    },
    "ui.wizard.step4.mehrfach_erzeugen": {
        "en": "Generate variables",
        "de": "Variablen erzeugen",
    },
    "ui.wizard.step4.mehrfach_erzeugt": {
        "en": (
            "{n} binary variables appended to the codebook draft — complete their "
            "definitions before coding."
        ),
        "de": (
            "{n} binäre Variablen an den Codebuch-Entwurf angehängt — vervollständige "
            "ihre Definitionen vor der Codierung."
        ),
    },

    # --- §6.9 ui.wizard.step5.* (Modelle) ---------------------------------
    "ui.wizard.step5.title": {"en": "Models", "de": "Modelle"},
    "ui.wizard.step5.intro": {
        "en": (
            "Add every LLM that should code your corpus. API keys are stored only in "
            "the project's .env file, never in config.yaml."
        ),
        "de": (
            "Füge jedes LLM hinzu, das dein Korpus codieren soll. API-Schlüssel werden "
            "nur in der .env-Datei des Projekts gespeichert, nie in der config.yaml."
        ),
    },
    "ui.wizard.step5.configured": {
        "en": "Configured models",
        "de": "Konfigurierte Modelle",
    },
    "ui.wizard.step5.add_header": {"en": "Add model", "de": "Modell hinzufügen"},
    "ui.wizard.step5.name": {"en": "Name", "de": "Name"},
    "ui.wizard.step5.provider": {"en": "Provider", "de": "Provider"},
    "ui.wizard.step5.base_url": {"en": "Base URL", "de": "Base-URL"},
    "ui.wizard.step5.modell_id": {"en": "Model ID", "de": "Modell-ID"},
    "ui.wizard.step5.key_env": {
        "en": "Key variable name (in .env)",
        "de": "Name der Schlüssel-Variable (in .env)",
    },
    "ui.wizard.step5.key_value": {
        "en": "API key (written to .env)",
        "de": "API-Schlüssel (wird in .env geschrieben)",
    },
    "ui.wizard.step5.temperature": {"en": "Temperature", "de": "Temperature"},
    "ui.wizard.step5.max_parallel": {
        "en": "Max. parallel requests",
        "de": "Max. parallele Anfragen",
    },
    "ui.wizard.step5.preis_prompt": {
        "en": "Price per 1k prompt tokens (EUR, optional)",
        "de": "Preis pro 1k Prompt-Tokens (EUR, optional)",
    },
    "ui.wizard.step5.preis_completion": {
        "en": "Price per 1k completion tokens (EUR, optional)",
        "de": "Preis pro 1k Completion-Tokens (EUR, optional)",
    },
    "ui.wizard.step5.test": {"en": "Test connection", "de": "Verbindung testen"},
    "ui.wizard.step5.test_ok": {
        "en": "Connection OK — {model} responded.",
        "de": "Verbindung OK — {model} hat geantwortet.",
    },
    "ui.wizard.step5.test_fail": {
        "en": "Connection failed: {message}",
        "de": "Verbindung fehlgeschlagen: {message}",
    },
    "ui.wizard.step5.warn_none": {
        "en": "No active model configured yet.",
        "de": "Noch kein aktives Modell konfiguriert.",
    },
    "ui.wizard.step5.warn_few": {
        "en": (
            "Fewer than 3 active coders: alpha can be computed with 2, but is weaker "
            "to interpret."
        ),
        "de": (
            "Weniger als 3 aktive Codierer: Alpha ist mit 2 berechenbar, aber "
            "schwächer interpretierbar."
        ),
    },
    "ui.wizard.step5.ollama_hint": {
        "en": "Ollama runs locally and needs no key. Start it with: ollama serve",
        "de": "Ollama läuft lokal und braucht keinen Schlüssel. Starten mit: ollama serve",
    },

    # --- §6.10 ui.wizard.step6.* (Reliabilität & Prüfung) -----------------
    "ui.wizard.step6.title": {
        "en": "Reliability & review",
        "de": "Reliabilität & Prüfung",
    },
    "ui.wizard.step6.stichprobe": {
        "en": "Random sample size (% of segments)",
        "de": "Zufallsstichprobe (% der Segmente)",
    },
    "ui.wizard.step6.dissens": {
        "en": "Include disagreement cases (diagnostic only, reported separately)",
        "de": "Dissens-Fälle einschließen (nur diagnostisch, getrennt ausgewiesen)",
    },
    "ui.wizard.step6.blind": {
        "en": "Blind review (model labels hidden)",
        "de": "Blindprüfung (Modell-Labels verborgen)",
    },
    "ui.wizard.step6.wiederholungen": {
        "en": "Repetitions per model (k>1 measures intra-coder consistency)",
        "de": "Wiederholungen pro Modell (k>1 misst die Intra-Coder-Konsistenz)",
    },

    # --- §6.11 ui.wizard.step7.* (Auswertung & Abschluss) -----------------
    "ui.wizard.step7.title": {"en": "Analysis", "de": "Auswertung"},
    "ui.wizard.step7.zeiteinheit": {"en": "Time unit", "de": "Zeiteinheit"},
    "ui.wizard.step7.zeiteinheit_help": {
        "en": (
            'Optional. "none" is fully supported — coding and reliability never '
            "require dates."
        ),
        "de": (
            'Optional. „keine" wird vollständig unterstützt — Codierung und '
            "Reliabilität erfordern nie Datumsangaben."
        ),
    },
    "ui.wizard.step7.datumsfeld": {"en": "Date field", "de": "Datumsfeld"},
    "ui.wizard.step7.ze_keine": {"en": "none", "de": "keine"},
    "ui.wizard.step7.ze_woche": {"en": "week", "de": "Woche"},
    "ui.wizard.step7.ze_monat": {"en": "month", "de": "Monat"},
    "ui.wizard.step7.ze_quartal": {"en": "quarter", "de": "Quartal"},
    "ui.wizard.step7.ze_jahr": {"en": "year", "de": "Jahr"},
    "ui.wizard.step7.extern_header": {
        "en": "External time series (CSV with columns: date, value)",
        "de": "Externe Zeitreihen (CSV mit Spalten: Datum, Wert)",
    },
    "ui.wizard.step7.extern_upload": {
        "en": "Upload CSV (stored in daten/extern/)",
        "de": "CSV hochladen (wird in daten/extern/ abgelegt)",
    },
    "ui.wizard.step7.extern_name": {"en": "Series name", "de": "Name der Reihe"},
    "ui.wizard.step7.extern_note": {
        "en": "Merged into the analysis from milestone M4.",
        "de": "Wird ab Milestone M4 in die Auswertung gemergt.",
    },
    "ui.wizard.step7.summary": {"en": "Summary", "de": "Zusammenfassung"},
    "ui.wizard.step7.cost_header": {
        "en": "Estimated cost per model",
        "de": "Geschätzte Kosten pro Modell",
    },
    "ui.wizard.step7.cost_row": {
        "en": "{model}: ~{eur} EUR",
        "de": "{model}: ~{eur} EUR",
    },
    "ui.wizard.step7.cost_note": {
        "en": (
            "Models without configured prices are estimated at 0 EUR (local models "
            "cost nothing)."
        ),
        "de": (
            "Modelle ohne hinterlegte Preise werden mit 0 EUR geschätzt (lokale "
            "Modelle kosten nichts)."
        ),
    },
    "ui.wizard.step7.cost_unavailable": {
        "en": "The cost estimate appears once documents are imported and segmented.",
        "de": "Die Kostenschätzung erscheint, sobald Dokumente importiert und segmentiert sind.",
    },
    "ui.wizard.step7.finish": {"en": "Project ready", "de": "Projekt startklar"},
    "ui.wizard.step7.finished": {
        "en": "Setup complete — continue on the dashboard.",
        "de": "Einrichtung abgeschlossen — weiter geht es im Dashboard.",
    },

    # --- §6.12 ui.dashboard.* ---------------------------------------------
    "ui.dashboard.title": {"en": "Dashboard", "de": "Dashboard"},
    "ui.dashboard.card_import.title": {"en": "1 · Import", "de": "1 · Import"},
    "ui.dashboard.card_import.docs": {
        "en": "{n} document(s)",
        "de": "{n} Dokument(e)",
    },
    "ui.dashboard.card_import.importer": {
        "en": "Importer: {name}",
        "de": "Importer: {name}",
    },
    "ui.dashboard.card_import.not_configured": {
        "en": "No data source configured — complete the wizard's data source step.",
        "de": "Keine Datenquelle konfiguriert — richte den Datenquelle-Schritt im Assistenten ein.",
    },
    "ui.dashboard.card_import.run": {"en": "Run import", "de": "Import starten"},
    "ui.dashboard.card_import.rerun": {
        "en": "Re-import (duplicates are skipped)",
        "de": "Erneut importieren (Duplikate werden übersprungen)",
    },
    "ui.dashboard.card_import.result": {
        "en": "{n_new} new / {n_skip} skipped (dedup).",
        "de": "{n_new} neu / {n_skip} übersprungen (Dedup).",
    },
    "ui.dashboard.card_segment.title": {
        "en": "2 · Segmentation",
        "de": "2 · Segmentierung",
    },
    "ui.dashboard.card_segment.segments": {
        "en": "{n} segment(s)",
        "de": "{n} Segment(e)",
    },
    "ui.dashboard.card_segment.strategie": {
        "en": "Strategy: {name}",
        "de": "Strategie: {name}",
    },
    "ui.dashboard.card_segment.run": {
        "en": "Segment new documents",
        "de": "Neue Dokumente segmentieren",
    },
    "ui.dashboard.card_segment.result": {
        "en": "{n} segment(s) created from {m} document(s).",
        "de": "{n} Segment(e) aus {m} Dokument(en) erstellt.",
    },
    "ui.dashboard.card_segment.warn_long": {
        "en": (
            "Document {doc}: very long segment(s) at position {positions} — consider "
            "a smaller segmentation unit."
        ),
        "de": (
            "Dokument {doc}: sehr lange(s) Segment(e) an Position {positions} — "
            "eventuell kleinere Einheit wählen."
        ),
    },
    "ui.dashboard.card_code.title": {"en": "3 · Coding", "de": "3 · Codierung"},
    "ui.dashboard.card_code.no_models": {
        "en": "No active models — configure them in the settings.",
        "de": "Keine aktiven Modelle — konfiguriere sie in den Einstellungen.",
    },
    "ui.dashboard.card_code.no_segments": {
        "en": "No segments yet — run import and segmentation first.",
        "de": "Noch keine Segmente — führe zuerst Import und Segmentierung aus.",
    },
    "ui.dashboard.card_code.start": {"en": "Start coding", "de": "Codierung starten"},
    "ui.dashboard.card_code.resume": {
        "en": "Resume coding",
        "de": "Codierung fortsetzen",
    },
    "ui.dashboard.card_code.mock_toggle": {
        "en": 'Test run with mock model (offline; coded as "<name> (mock)")',
        "de": 'Testlauf mit Mock-Modell (offline; codiert als „<name> (mock)")',
    },
    "ui.dashboard.card_code.progress": {
        "en": "Model {model}: {done}/{total} (ok {ok}, invalid {invalid})",
        "de": "Modell {model}: {done}/{total} (ok {ok}, invalid {invalid})",
    },
    "ui.dashboard.card_code.model_done": {
        "en": "Model {model}: {ok} valid, {invalid} invalid, {calls} calls, {tokens} tokens, {eur} EUR.",
        "de": "Modell {model}: {ok} gültig, {invalid} ungültig, {calls} Aufrufe, {tokens} Tokens, {eur} EUR.",
    },
    "ui.dashboard.card_code.done": {
        "en": "Coding finished.",
        "de": "Codierung abgeschlossen.",
    },
    "ui.dashboard.card_code.paused_hint": {
        "en": (
            "Model {model} paused: {message} — resuming fills the gaps; nothing is "
            "coded twice."
        ),
        "de": (
            "Modell {model} pausiert: {message} — beim Fortsetzen werden die Lücken "
            "gefüllt; nichts wird doppelt codiert."
        ),
    },
    "ui.dashboard.card_code.hint_resume": {
        "en": (
            "Runs can be interrupted at any time — stored codings are kept and the run "
            "resumes where it left off."
        ),
        "de": (
            "Läufe können jederzeit unterbrochen werden — gespeicherte Codierungen "
            "bleiben erhalten, der Lauf setzt an derselben Stelle fort."
        ),
    },
    "ui.dashboard.card_code.running": {
        "en": "Coding is running…",
        "de": "Codierung läuft…",
    },
    "ui.dashboard.card_code.col_valid": {"en": "Valid", "de": "Gültig"},
    "ui.dashboard.card_code.col_invalid": {"en": "Invalid", "de": "Ungültig"},
    "ui.dashboard.card_code.last_run": {
        "en": "Last run ({coder}): {status}",
        "de": "Letzter Lauf ({coder}): {status}",
    },
    "ui.dashboard.card_review.title": {
        "en": "4 · Manual review",
        "de": "4 · Manuelle Prüfung",
    },
    "ui.dashboard.card_review.status": {
        "en": "{n} human coding(s) by {m} coder(s).",
        "de": "{n} menschliche Codierung(en) von {m} Codierer(n).",
    },
    "ui.dashboard.card_review.m3_hint": {
        "en": "The guided blind-coding view arrives in milestone M3. Until then, use the CLI:",
        "de": "Die geführte Blindcodierungs-Ansicht folgt in Milestone M3. Bis dahin per CLI:",
    },
    "ui.dashboard.card_analyze.title": {"en": "5 · Analysis", "de": "5 · Auswertung"},
    "ui.dashboard.card_analyze.run": {"en": "Run analysis", "de": "Auswertung starten"},
    "ui.dashboard.card_analyze.done": {
        "en": "Analysis finished — files written:",
        "de": "Auswertung abgeschlossen — geschriebene Dateien:",
    },
    "ui.dashboard.card_analyze.coders": {
        "en": "Coders: {coder_group}",
        "de": "Codierer: {coder_group}",
    },
    "ui.dashboard.card_analyze.alpha_undefined": {
        "en": "n/a (too few overlapping codings)",
        "de": "n/v (zu wenige übereinstimmende Codierungen)",
    },
    "ui.dashboard.card_analyze.col_variable": {"en": "Variable", "de": "Variable"},
    "ui.dashboard.card_analyze.col_messniveau": {"en": "Level", "de": "Messniveau"},
    "ui.dashboard.card_analyze.col_alpha": {"en": "Alpha", "de": "Alpha"},
    "ui.dashboard.card_analyze.col_ci": {"en": "95% CI", "de": "95%-KI"},
    "ui.dashboard.card_analyze.col_agreement": {
        "en": "Agreement",
        "de": "Übereinstimmung",
    },
    "ui.dashboard.card_analyze.col_n": {"en": "n segments", "de": "n Segmente"},
    "ui.dashboard.card_analyze.col_coders": {"en": "Coders", "de": "Codierer"},

    # --- §6.13 ui.settings.* / ui.error.* ---------------------------------
    "ui.settings.title": {"en": "Settings", "de": "Einstellungen"},
    "ui.settings.note": {
        "en": "Changes are written to config.yaml.",
        "de": "Änderungen werden in die config.yaml geschrieben.",
    },
    "ui.error.project_load": {
        "en": "Could not load project: {message}",
        "de": "Projekt konnte nicht geladen werden: {message}",
    },
    "ui.error.config_invalid": {
        "en": "config.yaml is invalid: {message}",
        "de": "Die config.yaml ist ungültig: {message}",
    },
    "ui.error.codebuch_invalid": {
        "en": "codebuch.yaml is invalid: {message}",
        "de": "Die codebuch.yaml ist ungültig: {message}",
    },

    # --- §6.14 workflow guard errors --------------------------------------
    "error.config.importer_missing": {
        "en": (
            "No data source configured — set the 'import' section in config.yaml or "
            "use the setup wizard."
        ),
        "de": (
            "Keine Datenquelle konfiguriert — Abschnitt 'import' in der config.yaml "
            "setzen oder den Einrichtungs-Assistenten nutzen."
        ),
    },
    "error.config.no_active_models": {
        "en": (
            "No active models configured — add models in config.yaml or the setup "
            "wizard."
        ),
        "de": (
            "Keine aktiven Modelle konfiguriert — Modelle in der config.yaml oder im "
            "Einrichtungs-Assistenten hinzufügen."
        ),
    },

    # =====================================================================
    # GROUP B — migrated M1 strings (see M1 inventory + appendix §10)
    # German texts are verbatim from M1; placeholder names are the original
    # M1 variable names with format specs stripped.
    # =====================================================================

    # --- shared fragment (config.py:233 + importers/base.py:74) -----------
    "error.common.none": {"en": "(none)", "de": "(keine)"},

    # --- cli.py runtime: cmd_init -----------------------------------------
    "cli.init.created": {
        "en": "Project created at: {root}",
        "de": "Projekt angelegt unter: {root}",
    },
    "cli.init.templates_copied": {
        "en": "Templates copied: {names}",
        "de": "Vorlagen kopiert: {names}",
    },
    "cli.init.starter_missing": {
        "en": (
            "Warning: starter files not found in the package ({names}); create "
            "config.yaml and codebuch.yaml manually."
        ),
        "de": (
            "Warnung: Startdateien nicht im Paket gefunden ({names}); config.yaml "
            "und codebuch.yaml bitte manuell anlegen."
        ),
    },
    "cli.init.next_steps": {
        "en": (
            "Next steps: adjust config.yaml and codebuch.yaml, put your data into "
            "{eingang}, then run 'import'."
        ),
        "de": (
            "Nächste Schritte: config.yaml und codebuch.yaml anpassen, Daten nach "
            "{eingang} legen, dann 'import' ausführen."
        ),
    },

    # --- cli.py runtime: cmd_import ---------------------------------------
    "cli.import.result": {
        "en": "{n_new} new / {n_skip} skipped (dedup).",
        "de": "{n_new} neu / {n_skip} übersprungen (dedup).",
    },

    # --- cli.py runtime: cmd_segment --------------------------------------
    "cli.segment.warn_long": {
        "en": (
            "Warning: document {source_id} has very long segments (position "
            "{positions}); consider a smaller unit."
        ),
        "de": (
            "Warnung: Dokument {source_id} hat sehr lange Segmente (Position "
            "{positions}); eventuell kleinere Einheit wählen."
        ),
    },
    "cli.segment.result": {
        "en": "{n_segments} segment(s) created from {n_docs} document(s).",
        "de": "{n_segments} Segmente aus {n_docs} Dokument(en) erstellt.",
    },

    # --- cli.py runtime: cmd_code -----------------------------------------
    "cli.code.progress": {
        "en": "Model {modell}: {done}/{total} (ok {ok}, invalid {invalid})",
        "de": "Modell {modell}: {done}/{total} (ok {ok}, invalid {invalid})",
    },
    "cli.code.model_done": {
        "en": "Model {name}: {n_ok} valid, {n_invalid} invalid, {n_calls} calls, {tokens} tokens, {kosten} EUR.",
        "de": "Modell {name}: {n_ok} gültig, {n_invalid} ungültig, {n_calls} Aufrufe, {tokens} Tokens, {kosten} EUR.",
    },
    "cli.code.connection_failed": {
        "en": "Connection to the provider failed.",
        "de": "Verbindung zum Anbieter fehlgeschlagen.",
    },
    "cli.code.paused": {
        "en": (
            "Model {name}: run paused after {n} failed calls. {fehler}  After fixing "
            "the issue, run 'code' again — already coded segments are skipped."
        ),
        "de": (
            "Modell {name}: Lauf pausiert nach {n} fehlgeschlagenen Aufrufen. {fehler}"
            "  Nach Behebung 'code' erneut ausführen — bereits codierte Segmente "
            "werden übersprungen."
        ),
    },

    # --- cli.py runtime: cmd_review / _import_pruefliste / _read_strata ---
    "cli.review.no_codings": {
        "en": (
            "There are no codings yet. Please run 'code' first before importing a "
            "check list."
        ),
        "de": (
            "Es liegen noch keine Codierungen vor. Bitte zuerst 'code' ausführen, "
            "bevor eine Prüfliste importiert wird."
        ),
    },
    "cli.review.pruefliste_not_found": {
        "en": "Check list not found: {import_datei}.",
        "de": "Prüfliste nicht gefunden: {import_datei}.",
    },
    "cli.review.missing_column": {
        "en": "Check list invalid: column 'segment_id' is missing.",
        "de": "Prüfliste ungültig: Spalte 'segment_id' fehlt.",
    },
    "cli.review.invalid_segment_id": {
        "en": "Check list (row {i}): invalid segment_id '{seg_raw}'. Nothing was imported.",
        "de": "Prüfliste (Zeile {i}): ungültige segment_id '{seg_raw}'. Es wurde nichts importiert.",
    },
    "cli.review.segment_missing": {
        "en": (
            "Check list (row {i}): segment {segment_id} does not exist in the project "
            "database. Nothing was imported."
        ),
        "de": (
            "Prüfliste (Zeile {i}): Segment {segment_id} existiert nicht in der "
            "Projektdatenbank. Es wurde nichts importiert."
        ),
    },
    "cli.review.value_not_allowed": {
        "en": (
            "Check list (row {i}): value '{value}' for variable '{v}' (segment "
            "{segment_id}) is not allowed. Allowed: {allowed}. Nothing was imported."
        ),
        "de": (
            "Prüfliste (Zeile {i}): Wert '{value}' für Variable '{v}' (Segment "
            "{segment_id}) ist nicht erlaubt. Erlaubt: {allowed}. Es wurde nichts "
            "importiert."
        ),
    },
    "cli.review.imported_with_skipped": {
        "en": (
            "{n_written} manual coding(s) imported, {n_skipped} skipped (already "
            "present — overwrite with --ersetzen)."
        ),
        "de": (
            "{n_written} manuelle Codierung(en) importiert, {n_skipped} übersprungen "
            "(bereits vorhanden — mit --ersetzen überschreiben)."
        ),
    },
    "cli.review.imported": {
        "en": "{n_written} manual coding(s) imported.",
        "de": "{n_written} manuelle Codierung(en) importiert.",
    },
    "cli.review.pruefliste_written": {
        "en": "Check list written: {out_path}",
        "de": "Prüfliste geschrieben: {out_path}",
    },
    "cli.review.invalid_stratum": {
        "en": (
            "Check list (row {i}, segment {sid}): invalid stratum value '{stratum}'. "
            "Allowed values: zufall, dissens, gefiltert."
        ),
        "de": (
            "Prüfliste (Zeile {i}, Segment {sid}): ungültiger Stratum-Wert "
            "'{stratum}'. Erlaubte Werte: zufall, dissens, gefiltert."
        ),
    },

    # --- cli.py runtime: _print_report / cmd_analyze ----------------------
    "cli.analyze.report_title": {
        "en": "{title} (coders: {coder_group}):",
        "de": "{title} (Codierer: {coder_group}):",
    },
    "cli.analyze.alpha_undefined": {
        "en": "n/a (too few overlapping codings)",
        "de": "n/v (zu wenige übereinstimmende Codierungen)",
    },
    "cli.analyze.ci_suffix": {
        "en": " [95% CI {ci_low}–{ci_high}]",
        "de": " [95%-KI {ci_low}–{ci_high}]",
    },
    "cli.analyze.report_line": {
        "en": "  {name} ({messniveau}): alpha = {alpha_txt}; n={n_units} units, {n_coders} coders.",
        "de": "  {name} ({messniveau}): alpha = {alpha_txt}; n={n_units} Einheiten, {n_coders} Codierer.",
    },
    "cli.analyze.no_codings": {
        "en": "No codings yet. Please run 'code' first.",
        "de": "Noch keine Codierungen vorhanden. Bitte zuerst 'code' ausführen.",
    },
    "cli.analyze.warn_old_version": {
        "en": (
            "Warning: there are no codings for the current codebook version yet; the "
            "most recently coded version is analyzed. If needed, run 'code' with the "
            "current codebook first."
        ),
        "de": (
            "Warnung: Für die aktuelle Codebuch-Version liegen noch keine Codierungen "
            "vor; ausgewertet wird die zuletzt codierte Version. Bei Bedarf zuerst "
            "'code' mit dem aktuellen Codebuch ausführen."
        ),
    },
    "cli.analyze.title_random_sample": {
        "en": "Random sample",
        "de": "Zufallsstichprobe",
    },
    "cli.analyze.title_full_corpus": {
        "en": "whole corpus (full coding)",
        "de": "gesamter Korpus (Vollcodierung)",
    },
    "cli.analyze.title_reportable_llm": {
        "en": "Reportable ({llm_label}, LLM only)",
        "de": "Berichtbar ({llm_label}, nur LLM)",
    },
    "cli.analyze.title_diagnostic": {
        "en": "Diagnostic (incl. disagreement cases, LLM only)",
        "de": "Diagnostisch (inkl. Dissens-Fälle, nur LLM)",
    },
    "cli.analyze.warn_human_old_version": {
        "en": (
            "Warning: manual codings exist only for an earlier codebook version. "
            "Please re-import the check list under the current codebook version; "
            "human-LLM reliability is skipped."
        ),
        "de": (
            "Warnung: Manuelle Codierungen liegen nur für eine frühere "
            "Codebuch-Version vor. Bitte die Prüfliste unter der aktuellen "
            "Codebuch-Version erneut importieren; die Mensch-LLM-Reliabilität wird "
            "übersprungen."
        ),
    },
    "cli.analyze.warn_no_human_codings": {
        "en": (
            "Warning: no human codings present — without a human countersample no "
            "validity claim is possible; human×LLM reliability, confusion matrices "
            "and precision/recall/F1 are skipped."
        ),
        "de": (
            "Warnung: Keine Human-Codierungen vorhanden — ohne menschliches "
            "Gegensample ist keine Validitätsaussage möglich; "
            "Mensch×LLM-Reliabilität, Konfusionsmatrizen und Precision/Recall/F1 "
            "werden übersprungen."
        ),
    },
    "cli.analyze.warn_no_random_sample": {
        "en": (
            "Warning: no random-sample codings present — human-LLM reliability is not "
            "reported as reportable."
        ),
        "de": (
            "Warnung: Keine Zufallsstichproben-Codierungen vorhanden — die "
            "Mensch-LLM-Reliabilität wird nicht als berichtbar ausgewiesen."
        ),
    },
    "cli.analyze.title_reportable_human": {
        "en": "Reportable (human vs. LLM)",
        "de": "Berichtbar (Mensch vs. LLM)",
    },
    "cli.analyze.exports_written": {
        "en": "Exports written:",
        "de": "Exporte geschrieben:",
    },

    # --- cli.py argparse (build_parser / _add_project_options) ------------
    "cli.args.projekt": {
        "en": "Project name (under ./projekte/<name>) or path to the project folder.",
        "de": "Projektname (unter ./projekte/<name>) oder Pfad zum Projektordner.",
    },
    "cli.args.config": {
        "en": "Alternative path to config.yaml.",
        "de": "Abweichender Pfad zur config.yaml.",
    },
    "cli.args.codebuch": {
        "en": "Alternative path to codebuch.yaml.",
        "de": "Abweichender Pfad zur codebuch.yaml.",
    },
    "cli.args.db": {
        "en": "Alternative path to the project database.",
        "de": "Abweichender Pfad zur Projektdatenbank.",
    },
    "cli.args.ergebnisse": {
        "en": "Alternative output folder for results.",
        "de": "Abweichender Ausgabeordner für Ergebnisse.",
    },
    "cli.args.desc": {
        "en": "kodiak – local LLM-assisted qualitative mass analysis.",
        "de": "kodiak – lokale LLM-gestützte qualitative Massenanalyse.",
    },
    "cli.args.metavar_befehl": {"en": "command", "de": "befehl"},
    "cli.args.init": {
        "en": "Create a new project directory with templates.",
        "de": "Neues Projektverzeichnis mit Vorlagen anlegen.",
    },
    "cli.args.init_name": {
        "en": "Project name (under ./projekte/<name>) or target path.",
        "de": "Projektname (unter ./projekte/<name>) oder Zielpfad.",
    },
    "cli.args.import": {
        "en": "Import documents according to the config.",
        "de": "Dokumente gemäß Config importieren.",
    },
    "cli.args.segment": {
        "en": "Split documents into segments.",
        "de": "Dokumente in Segmente aufteilen.",
    },
    "cli.args.code": {
        "en": "Code segments with the models.",
        "de": "Segmente durch die Modelle codieren.",
    },
    "cli.args.mock": {
        "en": "Replace all models with the deterministic mock (offline).",
        "de": "Alle Modelle durch den deterministischen Mock ersetzen (offline).",
    },
    "cli.args.review": {
        "en": "Create a check list or import a completed one.",
        "de": "Prüfliste erzeugen oder ausgefüllt importieren.",
    },
    "cli.args.import_datei": {
        "en": "Import a completed check list (CSV) as human coding.",
        "de": "Ausgefüllte Prüfliste (CSV) als menschliche Codierung importieren.",
    },
    "cli.args.codierer": {
        "en": "Name of the human coder (overrides the CSV column).",
        "de": "Name des menschlichen Codierers (überschreibt die CSV-Spalte).",
    },
    "cli.args.ersetzen": {
        "en": (
            "On import, overwrite existing manual codings with the values from the "
            "check list (instead of skipping them)."
        ),
        "de": (
            "Beim Import vorhandene manuelle Codierungen mit den Werten aus der "
            "Prüfliste überschreiben (statt sie zu überspringen)."
        ),
    },
    "cli.args.analyze": {
        "en": "Compute reliability and export datasets.",
        "de": "Reliabilität berechnen und Datensätze exportieren.",
    },

    # --- config.py --------------------------------------------------------
    "error.config.regex_missing": {
        "en": "segmentierung.strategie == 'regex' requires a split pattern in the field 'regex'.",
        "de": "segmentierung.strategie == 'regex' erfordert ein Trennmuster im Feld 'regex'.",
    },
    "error.config.no_variables": {
        "en": "The codebook must define at least one variable.",
        "de": "Das Codebuch muss mindestens eine Variable definieren.",
    },
    "error.config.modell_id_required": {
        "en": "Model '{name}': field 'modell_id' is required (except for provider 'mock').",
        "de": "Modell '{name}': Feld 'modell_id' ist erforderlich (außer bei provider 'mock').",
    },
    "error.config.wiederholungen_min": {
        "en": "codierung.wiederholungen must be at least 1.",
        "de": "codierung.wiederholungen muss mindestens 1 sein.",
    },
    "error.config.ordinal_int": {
        "en": (
            "Variable '{name}': ordinal variable requires an integer as 'wert' "
            "(category '{label}' has '{wert}')."
        ),
        "de": (
            "Variable '{name}': ordinal-Variable erfordert eine ganze Zahl als 'wert' "
            "(Kategorie '{label}' hat '{wert}')."
        ),
    },
    "error.config.unknown_variable": {
        "en": "Unknown variable '{name}'. Known variables: {bekannt}.",
        "de": "Unbekannte Variable '{name}'. Bekannte Variablen: {bekannt}.",
    },
    "error.config.required_field_missing": {
        "en": "Required field '{field}' is missing.",
        "de": "Pflichtfeld '{field}' fehlt.",
    },
    "error.config.the_configuration": {
        "en": "the configuration",
        "de": "der Konfiguration",
    },
    "error.config.unknown_field": {
        "en": "Unknown field '{field}' in {parent}.",
        "de": "Unbekanntes Feld '{field}' in {parent}.",
    },
    "error.config.invalid_value_allowed": {
        "en": "Invalid value for {path} – allowed: {expected}.",
        "de": "Ungültiger Wert für {path} – erlaubt: {expected}.",
    },
    "error.config.invalid_value": {
        "en": "Invalid value for {path}.",
        "de": "Ungültiger Wert für {path}.",
    },
    "error.config.invalid_value_short": {
        "en": "Invalid value",
        "de": "Ungültiger Wert",
    },
    "error.config.error_in_file": {
        "en": "Error in {dateiname}: ",
        "de": "Fehler in {dateiname}: ",
    },
    "error.config.file_not_found": {
        "en": "File not found: {path}.",
        "de": "Datei nicht gefunden: {path}.",
    },
    "error.config.file_unreadable": {
        "en": "File '{path}' could not be read: {exc}.",
        "de": "Datei '{path}' konnte nicht gelesen werden: {exc}.",
    },
    "error.config.invalid_yaml": {
        "en": "File '{name}' does not contain valid YAML: {exc}.",
        "de": "Datei '{name}' enthält kein gültiges YAML: {exc}.",
    },
    "error.config.not_a_mapping": {
        "en": "Error in {name}: file must contain a YAML mapping.",
        "de": "Fehler in {name}: Datei muss ein YAML-Mapping enthalten.",
    },
    "error.config.data_file_not_found": {
        "en": "Data file '{raw}' not found. Searched in: {cand0} and {cand1}.",
        "de": "Datendatei '{raw}' nicht gefunden. Gesucht in: {cand0} und {cand1}.",
    },

    # --- config.py: init_project (new in M2, contract §2.3) ----------------
    "error.project.exists": {
        "en": "A project already exists at {path}.",
        "de": "Unter {path} existiert bereits ein Projekt.",
    },

    # --- db.py ------------------------------------------------------------
    "error.db.document_not_found": {
        "en": "Document with id {document_id} not found.",
        "de": "Dokument mit id {document_id} nicht gefunden.",
    },
    "error.db.segment_not_found": {
        "en": "Segment with id {segment_id} not found.",
        "de": "Segment mit id {segment_id} nicht gefunden.",
    },
    "error.db.coder_not_found": {
        "en": "Coder with id {coder_id} not found.",
        "de": "Codierer mit id {coder_id} nicht gefunden.",
    },

    # --- coding.py (prescribed keys, binding) -----------------------------
    "error.coding.key_missing": {
        "en": (
            "API key missing: environment variable '{key_env}' is not set. Please "
            "store the key in the .env file or the environment."
        ),
        "de": (
            "API-Schlüssel fehlt: Umgebungsvariable '{key_env}' ist nicht gesetzt. "
            "Bitte den Schlüssel in der .env-Datei oder der Umgebung hinterlegen."
        ),
    },
    "error.coding.ollama_unreachable": {
        "en": (
            "Connection to Ollama failed. Is the Ollama service running? Start it "
            "with 'ollama serve'. Details: {exc}"
        ),
        "de": (
            "Verbindung zu Ollama fehlgeschlagen. Läuft der Ollama-Dienst? Starten "
            "mit 'ollama serve'. Details: {exc}"
        ),
    },
    "error.coding.llm_call_failed": {
        "en": "LLM call failed: {exc}",
        "de": "LLM-Aufruf fehlgeschlagen: {exc}",
    },

    # --- segmenter.py -----------------------------------------------------
    "error.segmenter.regex_required": {
        "en": "The 'regex' strategy requires a split pattern (regex).",
        "de": "Für die Strategie 'regex' muss ein Trennmuster (regex) angegeben werden.",
    },
    "error.segmenter.zusammenhaengend_v2": {
        "en": "Strategy 'zusammenhaengend' is available from v2 on.",
        "de": "Strategie 'zusammenhaengend' erst ab v2 verfügbar.",
    },
    "error.segmenter.unknown_strategy": {
        "en": (
            "Unknown segmentation strategy '{strategie}' – allowed: ganzer_text, "
            "absaetze, regex, zusammenhaengend."
        ),
        "de": (
            "Unbekannte Segmentierungsstrategie '{strategie}' – erlaubt: ganzer_text, "
            "absaetze, regex, zusammenhaengend."
        ),
    },
    "error.segmenter.invalid_regex": {
        "en": "Invalid split pattern (regex): {exc}",
        "de": "Ungültiges Trennmuster (regex): {exc}",
    },

    # --- importers/base.py ------------------------------------------------
    "error.importers.unknown_importer": {
        "en": "Unknown importer '{name}'. Available importers: {verfuegbar}.",
        "de": "Unbekannter Importer '{name}'. Verfügbare Importer: {verfuegbar}.",
    },

    # --- importers/generic_csv.py -----------------------------------------
    "error.generic_csv.params_mapping": {
        "en": "generic_csv: 'params' must be a mapping with 'datei' and 'spalten'.",
        "de": "generic_csv: 'params' muss ein Mapping mit 'datei' und 'spalten' sein.",
    },
    "error.generic_csv.datei_required": {
        "en": "generic_csv: required field 'datei' (path to the CSV file) is missing or invalid.",
        "de": "generic_csv: Pflichtfeld 'datei' (Pfad zur CSV-Datei) fehlt oder ist ungültig.",
    },
    "error.generic_csv.spalten_required": {
        "en": "generic_csv: required field 'spalten' (column mapping) is missing or is not a mapping.",
        "de": "generic_csv: Pflichtfeld 'spalten' (Spaltenzuordnung) fehlt oder ist kein Mapping.",
    },
    "error.generic_csv.spalte_required": {
        "en": "generic_csv: column mapping 'spalten.{pflicht}' is required and must be a column name.",
        "de": "generic_csv: Spaltenzuordnung 'spalten.{pflicht}' ist erforderlich und muss ein Spaltenname sein.",
    },
    "error.generic_csv.datum_column": {
        "en": "generic_csv: 'spalten.datum' must be a column name (string) or omitted.",
        "de": "generic_csv: 'spalten.datum' muss ein Spaltenname (String) oder weggelassen sein.",
    },
    "error.generic_csv.meta_list": {
        "en": "generic_csv: 'spalten.meta' must be a list of column names.",
        "de": "generic_csv: 'spalten.meta' muss eine Liste von Spaltennamen sein.",
    },
    "error.generic_csv.file_not_found": {
        "en": "generic_csv: CSV file not found: {path}.",
        "de": "generic_csv: CSV-Datei nicht gefunden: {path}.",
    },
    "error.generic_csv.file_unreadable": {
        "en": "generic_csv: CSV file '{path}' could not be read: {exc}.",
        "de": "generic_csv: CSV-Datei '{path}' konnte nicht gelesen werden: {exc}.",
    },
    "error.generic_csv.columns_missing": {
        "en": "generic_csv: column(s) {cols} missing in '{path}'. Existing columns: {vorhanden}.",
        "de": "generic_csv: Spalte(n) {cols} fehlen in '{path}'. Vorhandene Spalten: {vorhanden}.",
    },

    # =====================================================================
    # GROUP C — M3 strings (M3_CONTRACT §9, verbatim)
    # =====================================================================

    # --- §9.1 errors & workflow warnings ----------------------------------
    "error.db.notiz_typ": {
        "en": "Invalid note type: {typ} (allowed: unsicher, fund).",
        "de": "Ungültiger Notiz-Typ: {typ} (erlaubt: unsicher, fund).",
    },
    "error.config.stichprobe_min_n": {
        "en": "stichprobe_min_n must be 0 or greater.",
        "de": "stichprobe_min_n muss 0 oder größer sein.",
    },
    "error.config.stichprobe_prozent": {
        "en": "pruefung.stichprobe_prozent must be between 0 and 100.",
        "de": "pruefung.stichprobe_prozent muss zwischen 0 und 100 liegen.",
    },
    "error.workflow.keine_pruefliste": {
        "en": "No review list found at {path}. Draw a sample first (blind-coding page, or CLI: review).",
        "de": "Keine Prüfliste unter {path} gefunden. Ziehe zuerst eine Stichprobe (Seite Blindcodierung, oder CLI: review).",
    },
    "error.workflow.stichprobe_leer": {
        "en": "Sample size is 0 — set stichprobe_prozent or stichprobe_min_n in config.yaml.",
        "de": "Die Stichprobengröße ist 0 — setze stichprobe_prozent oder stichprobe_min_n in der config.yaml.",
    },
    "error.workflow.wert_unzulaessig": {
        "en": "Value {wert} is not allowed for variable {variable}.",
        "de": "Wert {wert} ist für Variable {variable} nicht zulässig.",
    },
    "workflow.review.warn_small_cells": {
        "en": "Variable {variable}: a random sample of {n} yields about {erwartet} cases per category ({kategorien} categories) — fewer than 20. Consider raising stichprobe_min_n.",
        "de": "Variable {variable}: eine Zufallsstichprobe von {n} ergibt voraussichtlich {erwartet} Fälle pro Kategorie ({kategorien} Kategorien) — weniger als 20. Erwäge, stichprobe_min_n zu erhöhen.",
    },
    "workflow.review.warn_min_n_capped": {
        "en": "stichprobe_min_n ({min_n}) exceeds the number of segments ({n}) — the sample contains every segment.",
        "de": "stichprobe_min_n ({min_n}) übersteigt die Zahl der Segmente ({n}) — die Stichprobe enthält alle Segmente.",
    },
    "workflow.review.warn_few_humans": {
        "en": "Fewer than two human coders are registered. Human×LLM reliability from a single coder is possible but weaker to interpret.",
        "de": "Es sind weniger als zwei menschliche Codierer registriert. Mensch×LLM-Reliabilität von nur einer Person ist möglich, aber schwächer interpretierbar.",
    },
    "workflow.analyze.warn_few_humans": {
        "en": "Human codings come from a single coder — reportable, but weaker to interpret than multiple human coders.",
        "de": "Die Human-Codierungen stammen von einer einzelnen Person — berichtbar, aber schwächer interpretierbar als mehrere menschliche Codierer.",
    },
    "workflow.pilot.order_skipped": {
        "en": "Category-order test skipped: the codebook has no nominal variable with at least two categories (for ordinal scales the order is meaningful and stays fixed).",
        "de": "Reihenfolge-Test übersprungen: das Codebuch enthält keine nominale Variable mit mindestens zwei Kategorien (bei Ordinalskalen ist die Reihenfolge bedeutsam und bleibt fix).",
    },

    # --- §9.2 cli.* -------------------------------------------------------
    "cli.args.pilot": {
        "en": "Run a pilot round on a small random sample (recommended before full coding).",
        "de": "Pilotrunde auf einer kleinen Zufallsstichprobe ausführen (empfohlen vor der Vollcodierung).",
    },
    "cli.args.pilot_n": {
        "en": "Pilot sample size (default 30).",
        "de": "Stichprobengröße für den Pilot (Standard 30).",
    },
    "cli.args.reihenfolge_test": {
        "en": "Additionally code the pilot sample with permuted category order (nominal variables only, diagnostic).",
        "de": "Pilotsample zusätzlich mit permutierter Kategorien-Reihenfolge codieren (nur nominale Variablen, diagnostisch).",
    },
    "cli.pilot.sample": {
        "en": "Pilot sample: {n} segments ({path}).",
        "de": "Pilotstichprobe: {n} Segmente ({path}).",
    },
    "cli.pilot.konsistenz_titel": {
        "en": "Consistency between models (diagnostic, pilot sample)",
        "de": "Konsistenz zwischen Modellen (diagnostisch, Pilotstichprobe)",
    },
    "cli.pilot.dissens": {
        "en": "{n} segments with disagreement between the models.",
        "de": "{n} Segmente mit Dissens zwischen den Modellen.",
    },
    "cli.pilot.order_titel": {
        "en": "Category-order test (diagnostic)",
        "de": "Reihenfolge-Test (diagnostisch)",
    },
    "cli.pilot.order_zeile": {
        "en": "{variable} / {coder}: max shift {shift} percentage points.",
        "de": "{variable} / {coder}: maximale Verschiebung {shift} Prozentpunkte.",
    },
    "cli.pilot.hinweis": {
        "en": "Review the dissent cases, sharpen the codebook (distinction rules), then repeat the pilot. Start full coding only afterwards.",
        "de": "Sichte die Dissens-Fälle, schärfe das Codebuch (Abgrenzungsregeln) und wiederhole den Pilot. Starte die Vollcodierung erst danach.",
    },
    "cli.analyze.confusion_titel": {
        "en": "Confusion vs. human codings (random sample)",
        "de": "Konfusion gegen Human-Codierungen (Zufallsstichprobe)",
    },
    "cli.analyze.confusion_zeile": {
        "en": "{coder} / {variable}: accuracy {accuracy}, n={n}.",
        "de": "{coder} / {variable}: Trefferquote {accuracy}, n={n}.",
    },
    "cli.analyze.reports": {
        "en": "HTML reports: {reliab} plus {n} document report(s) in {dir}.",
        "de": "HTML-Berichte: {reliab} sowie {n} Dokumentbericht(e) in {dir}.",
    },

    # --- §9.3 report.* (both HTML templates) ------------------------------
    "report.titel_reliabilitaet": {
        "en": "Reliability report",
        "de": "Reliabilitätsbericht",
    },
    "report.titel_dokument": {"en": "Document report", "de": "Dokumentbericht"},
    "report.projekt": {"en": "Project", "de": "Projekt"},
    "report.erstellt": {"en": "Generated", "de": "Erstellt"},
    "report.prompt_version": {"en": "Prompt version", "de": "Prompt-Version"},
    "report.n_segmente": {"en": "Segments", "de": "Segmente"},
    "report.ohne_datum": {"en": "no date", "de": "ohne Datum"},
    "report.quelle": {"en": "Source", "de": "Quelle"},
    "report.warnungen": {"en": "Warnings", "de": "Warnungen"},
    "report.mensch": {"en": "Human", "de": "Mensch"},
    "report.typ.llm": {"en": "LLM", "de": "LLM"},
    "report.typ.human": {"en": "human", "de": "Mensch"},
    "report.block.mensch_llm": {
        "en": "Human×LLM (primary reportable metric, random sample)",
        "de": "Mensch×LLM (primäre berichtbare Kennzahl, Zufallsstichprobe)",
    },
    "report.block.llm": {
        "en": "Consistency between models ({bereich})",
        "de": "Konsistenz zwischen Modellen ({bereich})",
    },
    "report.block.llm_diagnostisch": {
        "en": "Consistency between models (random sample + dissent cases, diagnostic)",
        "de": "Konsistenz zwischen Modellen (Zufallsstichprobe + Dissens-Fälle, diagnostisch)",
    },
    "report.bereich.zufallsstichprobe": {
        "en": "random sample",
        "de": "Zufallsstichprobe",
    },
    "report.bereich.gesamter_korpus": {"en": "entire corpus", "de": "gesamter Korpus"},
    "report.block.hinweis_konsistenz": {
        "en": "Agreement between LLMs is reported as consistency between models — it is no evidence of validity or reliability (correlated errors).",
        "de": "Übereinstimmung zwischen LLMs wird als Konsistenz zwischen Modellen ausgewiesen — sie ist kein Validitäts- oder Reliabilitätsnachweis (korrelierte Fehler).",
    },
    "report.spalte.variable": {"en": "Variable", "de": "Variable"},
    "report.spalte.alpha": {"en": "Alpha", "de": "Alpha"},
    "report.spalte.ci": {"en": "95% CI", "de": "95%-KI"},
    "report.spalte.prozent": {"en": "% agreement", "de": "%-Übereinstimmung"},
    "report.spalte.n_units": {"en": "Units", "de": "Einheiten"},
    "report.spalte.n_coders": {"en": "Coders", "de": "Codierer"},
    "report.spalte.messniveau": {"en": "Level", "de": "Messniveau"},
    "report.paarmatrix": {"en": "Pairwise alpha", "de": "Paarweises Alpha"},
    "report.konfusion_titel": {
        "en": "Confusion matrices and precision/recall/F1 (model vs. human, random sample)",
        "de": "Konfusionsmatrizen und Precision/Recall/F1 (Modell vs. Mensch, Zufallsstichprobe)",
    },
    "report.konfusion_intro": {
        "en": "The primary reportable metric is Human×LLM on the random sample. Rows: human reference. Columns: model prediction.",
        "de": "Die primäre berichtbare Kennzahl ist Mensch×LLM auf der Zufallsstichprobe. Zeilen: menschliche Referenz. Spalten: Modell-Vorhersage.",
    },
    "report.keine_human": {
        "en": "No human codings yet — Human×LLM, confusion matrices and precision/recall/F1 appear here once the random sample has been coded manually.",
        "de": "Noch keine Human-Codierungen — Mensch×LLM, Konfusionsmatrizen und Precision/Recall/F1 erscheinen hier, sobald die Zufallsstichprobe manuell codiert wurde.",
    },
    "report.spalte.kategorie": {"en": "Category", "de": "Kategorie"},
    "report.spalte.precision": {"en": "Precision", "de": "Precision"},
    "report.spalte.recall": {"en": "Recall", "de": "Recall"},
    "report.spalte.f1": {"en": "F1", "de": "F1"},
    "report.spalte.support": {"en": "Support (reference)", "de": "Fälle (Referenz)"},
    "report.accuracy": {"en": "Accuracy", "de": "Trefferquote"},
    "report.n_paare": {"en": "Pairs", "de": "Paare"},
    "report.fn_hinweis": {
        "en": "The relevance filter is enabled, but no false-negative estimate exists yet (stratum 'gefiltert'). Until it does, filtered-out segments are an unmonitored blind spot.",
        "de": "Der Relevanzfilter ist aktiviert, aber es liegt noch keine False-Negative-Schätzung vor (Stratum ‚gefiltert‘). Bis dahin sind verworfene Segmente ein unkontrollierter blinder Fleck.",
    },
    "report.invalid_titel": {
        "en": "Valid and invalid codings per coder",
        "de": "Gültige und ungültige Codierungen pro Codierer",
    },
    "report.spalte.coder": {"en": "Coder", "de": "Codierer"},
    "report.spalte.typ": {"en": "Type", "de": "Typ"},
    "report.spalte.n_valid": {"en": "Valid", "de": "Gültig"},
    "report.spalte.n_invalid": {"en": "Invalid", "de": "Ungültig"},
    "report.spalte.quote": {"en": "Invalid share", "de": "Invalid-Quote"},
    "report.legende": {"en": "Legend", "de": "Legende"},
    "report.coder_auswahl": {"en": "Coder", "de": "Codierer"},
    "report.variable_auswahl": {"en": "Variable", "de": "Variable"},
    "report.codierungen_titel": {
        "en": "Codings per segment",
        "de": "Codierungen pro Segment",
    },
    "report.segment": {"en": "Segment {position}", "de": "Segment {position}"},
    "report.beleg": {"en": "Quotes", "de": "Belege"},
    "report.begruendung": {"en": "Rationale", "de": "Begründung"},
    "report.invalid_badge": {"en": "invalid", "de": "ungültig"},
    "report.invalid_grund": {"en": "Reason", "de": "Grund"},
    "report.blind_hinweis": {
        "en": "Blindness rule: whoever has seen the model labels of a segment must not blind-code that segment anymore (see docs/methode.md).",
        "de": "Blindheits-Regel: Wer die Modell-Labels eines Segments gesehen hat, codiert dieses Segment nicht mehr blind (siehe docs/methode.md).",
    },
    "report.erklaerung": {
        "en": "Reportable values come from the random sample only; dissent-based analyses are diagnostic. Generated by kodiak.",
        "de": "Berichtbare Werte stammen ausschließlich aus der Zufallsstichprobe; Dissens-Analysen sind diagnostisch. Erzeugt von kodiak.",
    },

    # --- §9.4 pages & dashboard/wizard additions --------------------------
    "ui.pages.pilot": {"en": "Pilot", "de": "Pilot"},
    "ui.pages.review": {"en": "Blind coding", "de": "Blindcodierung"},
    "ui.pages.results": {"en": "Results", "de": "Ergebnisse"},
    "ui.dashboard.code.pilot_hinweis": {
        "en": "No pilot run yet — a pilot round on a small sample is strongly recommended before full coding (page 'Pilot').",
        "de": "Noch kein Pilot durchgeführt — vor der Vollcodierung ist eine Pilotrunde auf einer kleinen Stichprobe dringend empfohlen (Seite ‚Pilot‘).",
    },
    "ui.dashboard.review.status": {
        "en": "{n} human codings by {k} coder(s).",
        "de": "{n} Human-Codierungen von {k} Codierer(n).",
    },
    "ui.dashboard.review.zur_seite": {
        "en": "Open blind coding",
        "de": "Blindcodierung öffnen",
    },
    "ui.dashboard.analyze.reports_hinweis": {
        "en": "Also writes reliabilitaet.html and document reports (page 'Results').",
        "de": "Schreibt auch reliabilitaet.html und Dokumentberichte (Seite ‚Ergebnisse‘).",
    },
    "ui.wizard.step6.min_n": {
        "en": "Minimum sample size (absolute)",
        "de": "Mindest-Stichprobengröße (absolut)",
    },
    "ui.wizard.step6.min_n_help": {
        "en": "The sample is the maximum of the percentage draw and this absolute number. Aim for at least 20 expected cases per category.",
        "de": "Gezogen wird das Maximum aus Prozentwert und dieser absoluten Zahl. Ziel: mindestens 20 erwartete Fälle pro Kategorie.",
    },

    # --- §9.5 ui.review.* (blind-coding page) -----------------------------
    # NB (dedupe): the contract lists ui.review.zurueck ("Back"/"Zurück") and
    # ui.review.weiter ("Next"/"Weiter"); these are byte-identical to the
    # generic ui.common.back / ui.common.next, so they are NOT duplicated here.
    # Callers use ui.common.back / ui.common.next (reported to orchestrator).
    "ui.review.titel": {"en": "Blind coding", "de": "Blindcodierung"},
    "ui.review.intro": {
        "en": "Code the drawn sample without seeing any model output. One segment per card; pick one category per variable.",
        "de": "Codiere die gezogene Stichprobe, ohne Modell-Ausgaben zu sehen. Ein Segment pro Karte; wähle je Variable eine Kategorie.",
    },
    "ui.review.warn_blind": {
        "en": "You viewed model labels in this session (pilot or results). Segments whose model labels you have seen must not be blind-coded anymore (docs/methode.md).",
        "de": "Du hast in dieser Sitzung Modell-Labels gesehen (Pilot oder Ergebnisse). Segmente, deren Modell-Labels du gesehen hast, dürfen nicht mehr blind codiert werden (docs/methode.md).",
    },
    "ui.review.keine_pruefliste": {
        "en": "No sample drawn yet.",
        "de": "Noch keine Stichprobe gezogen.",
    },
    "ui.review.ziehen": {"en": "Draw sample", "de": "Stichprobe ziehen"},
    "ui.review.gezogen": {
        "en": "Sample drawn: {n_zufall} random + {n_dissens} dissent segments ({path}).",
        "de": "Stichprobe gezogen: {n_zufall} Zufalls- + {n_dissens} Dissens-Segmente ({path}).",
    },
    "ui.review.redraw_hint": {
        "en": "A sample already exists. To redraw, delete {path} — only before anyone has coded.",
        "de": "Es existiert bereits eine Stichprobe. Zum Neuziehen lösche {path} — nur bevor jemand codiert hat.",
    },
    "ui.review.coder_label": {"en": "Who is coding?", "de": "Wer codiert?"},
    "ui.review.coder_neu": {"en": "New coder name", "de": "Neuer Codierername"},
    "ui.review.start": {"en": "Start coding", "de": "Codierung starten"},
    "ui.review.fortschritt": {
        "en": "{done} of {total} segments coded",
        "de": "{done} von {total} Segmenten codiert",
    },
    "ui.review.segment_pos": {
        "en": "Segment {i} of {total}",
        "de": "Segment {i} von {total}",
    },
    "ui.review.kontext": {"en": "Document context", "de": "Dokumentkontext"},
    "ui.review.tastatur": {
        "en": "Keyboard: press the highlighted key to pick a category for the current variable.",
        "de": "Tastatur: Drücke die hervorgehobene Taste, um für die aktuelle Variable eine Kategorie zu wählen.",
    },
    "ui.review.saved": {"en": "Saved — next segment.", "de": "Gespeichert — nächstes Segment."},
    "ui.review.kommentar": {"en": "Comment (optional)", "de": "Kommentar (optional)"},
    "ui.review.kommentar_speichern": {
        "en": "Save comment",
        "de": "Kommentar speichern",
    },
    "ui.review.kommentar_gespeichert": {
        "en": "Comment saved.",
        "de": "Kommentar gespeichert.",
    },
    "ui.review.kommentar_kein_coding": {
        "en": (
            "Pick a category first — a comment can only be saved once the "
            "segment is coded."
        ),
        "de": (
            "Bitte zuerst eine Kategorie wählen — ein Kommentar kann erst "
            "gespeichert werden, wenn das Segment codiert ist."
        ),
    },
    "ui.review.unsicher": {"en": "Mark as uncertain", "de": "Als unsicher markieren"},
    "ui.review.fund_label": {
        "en": "Report a find (relevant passage outside the sample)",
        "de": "Fund melden (relevante Stelle außerhalb der Stichprobe)",
    },
    "ui.review.fund_senden": {"en": "Report find", "de": "Fund melden"},
    "ui.review.fund_gespeichert": {"en": "Find saved.", "de": "Fund gespeichert."},
    "ui.review.notiz_loeschen": {"en": "Delete", "de": "Löschen"},
    "ui.review.fertig": {
        "en": "All {total} segments coded — thank you. Run the analysis to compute Human×LLM reliability.",
        "de": "Alle {total} Segmente codiert — danke. Führe die Auswertung aus, um die Mensch×LLM-Reliabilität zu berechnen.",
    },
    "ui.review.codebuch_titel": {"en": "Codebook", "de": "Codebuch"},
    "ui.review.abgrenzung": {"en": "Distinction", "de": "Abgrenzung"},
    "ui.review.beispiele_pos": {"en": "Positive examples", "de": "Positive Beispiele"},
    "ui.review.beispiele_neg": {"en": "Negative examples", "de": "Negative Beispiele"},

    # --- §9.6 ui.pilot.* & ui.results.* -----------------------------------
    "ui.pilot.intro": {
        "en": "Strongly recommended before full coding: code a small random sample with all models, inspect the disagreements, sharpen the codebook, repeat. Codebook changes create a new prompt version; pilot codings under the current version count toward the full run (resume).",
        "de": "Vor der Vollcodierung dringend empfohlen: Codiere eine kleine Zufallsstichprobe mit allen Modellen, sichte die Dissens-Fälle, schärfe das Codebuch, wiederhole. Codebuch-Änderungen erzeugen eine neue Prompt-Version; Pilot-Codierungen unter der aktuellen Version zählen für den Volllauf (Resume).",
    },
    "ui.pilot.n_label": {"en": "Sample size", "de": "Stichprobengröße"},
    "ui.pilot.order_label": {
        "en": "Category-order test (nominal variables, diagnostic)",
        "de": "Reihenfolge-Test (nominale Variablen, diagnostisch)",
    },
    "ui.pilot.order_help": {
        "en": "Codes the sample a second time with permuted category order and shows distribution shifts (position bias). Never enters analyses.",
        "de": "Codiert die Stichprobe ein zweites Mal mit permutierter Kategorien-Reihenfolge und zeigt Verteilungsverschiebungen (Positions-Bias). Fließt nie in Auswertungen ein.",
    },
    "ui.pilot.start": {"en": "Start pilot", "de": "Pilot starten"},
    "ui.pilot.laeuft": {"en": "Pilot running…", "de": "Pilot läuft…"},
    "ui.pilot.stats": {
        "en": "{modell}: {ok} valid, {invalid} invalid",
        "de": "{modell}: {ok} gültig, {invalid} ungültig",
    },
    "ui.pilot.konsistenz": {
        "en": "Consistency between models (diagnostic)",
        "de": "Konsistenz zwischen Modellen (diagnostisch)",
    },
    "ui.pilot.konfusion": {
        "en": "Confusion between two models",
        "de": "Konfusion zwischen zwei Modellen",
    },
    "ui.pilot.paar_label": {"en": "Model pair", "de": "Modellpaar"},
    "ui.pilot.dissens_titel": {"en": "Dissent cases", "de": "Dissens-Fälle"},
    "ui.pilot.kein_dissens": {
        "en": "No disagreements in this sample.",
        "de": "Keine Dissens-Fälle in dieser Stichprobe.",
    },
    "ui.pilot.order_titel": {"en": "Category-order test", "de": "Reihenfolge-Test"},
    "ui.pilot.order_spalte_original": {
        "en": "Share (original)",
        "de": "Anteil (original)",
    },
    "ui.pilot.order_spalte_permutiert": {
        "en": "Share (permuted)",
        "de": "Anteil (permutiert)",
    },
    "ui.pilot.order_spalte_shift": {"en": "Max shift", "de": "Max. Verschiebung"},
    "ui.pilot.naechste_schritte": {
        "en": "Next: sharpen the distinction rules in the codebook for the dissent cases, then repeat the pilot. Start full coding from the dashboard afterwards.",
        "de": "Als Nächstes: Schärfe im Codebuch die Abgrenzungsregeln für die Dissens-Fälle und wiederhole den Pilot. Starte danach die Vollcodierung im Dashboard.",
    },
    "ui.results.intro": {
        "en": "Generate and download reports and exports. Opening reports reveals model labels — mind the blindness rule.",
        "de": "Erzeuge und lade Berichte und Exporte herunter. Berichte zeigen Modell-Labels — beachte die Blindheits-Regel.",
    },
    "ui.results.generieren": {
        "en": "Run analysis and generate reports",
        "de": "Auswertung ausführen und Berichte erzeugen",
    },
    "ui.results.erzeugt": {
        "en": "Analysis finished. Files in {dir}.",
        "de": "Auswertung abgeschlossen. Dateien in {dir}.",
    },
    "ui.results.leer": {
        "en": "No results yet — run the analysis first.",
        "de": "Noch keine Ergebnisse — führe zuerst die Auswertung aus.",
    },
    "ui.results.dateien": {"en": "Files", "de": "Dateien"},
    "ui.results.download": {"en": "Download", "de": "Herunterladen"},

    # =====================================================================
    # GROUP D — M4 strings (M4_CONTRACT §9, verbatim)
    # =====================================================================

    # --- config validation ------------------------------------------------
    "error.config.gefiltert_prozent": {
        "en": "pruefung.gefiltert_prozent must be between 0 and 100.",
        "de": "pruefung.gefiltert_prozent muss zwischen 0 und 100 liegen.",
    },
    "error.config.gefiltert_min_n": {
        "en": "pruefung.gefiltert_min_n must be 0 or greater.",
        "de": "pruefung.gefiltert_min_n muss 0 oder größer sein.",
    },
    "error.config.variable_name_reserved": {
        "en": "Variable name '{name}' is reserved: names starting with '_' are used internally.",
        "de": "Variablenname ‚{name}‘ ist reserviert: Namen mit führendem ‚_‘ werden intern verwendet.",
    },

    # --- relevance filter (module + CLI) ----------------------------------
    "error.filter.nicht_aktiv": {
        "en": "The relevance filter is not enabled (relevanzfilter.aktiv: false).",
        "de": "Der Relevanzfilter ist nicht aktiviert (relevanzfilter.aktiv: false).",
    },
    "error.filter.methode_fehlt": {
        "en": "relevanzfilter.methode is not set (schlagwoerter | llm | beides).",
        "de": "relevanzfilter.methode ist nicht gesetzt (schlagwoerter | llm | beides).",
    },
    "error.filter.schlagwoerter_fehlen": {
        "en": "Method '{methode}' requires a non-empty keyword list (relevanzfilter.schlagwoerter).",
        "de": "Methode ‚{methode}‘ erfordert eine nicht-leere Schlagwortliste (relevanzfilter.schlagwoerter).",
    },
    "error.filter.modell_fehlt": {
        "en": "Method '{methode}' requires a filter model (relevanzfilter.modell).",
        "de": "Methode ‚{methode}‘ erfordert ein Filtermodell (relevanzfilter.modell).",
    },
    "error.filter.modell_unbekannt": {
        "en": "Filter model '{name}' is not defined under 'modelle'.",
        "de": "Filtermodell ‚{name}‘ ist unter ‚modelle‘ nicht definiert.",
    },
    "error.filter.keine_segmente": {
        "en": "No segments to filter. Run segmentation first.",
        "de": "Keine Segmente zum Filtern vorhanden. Zuerst die Segmentierung ausführen.",
    },
    "error.filter.provider": {
        "en": "Provider error during relevance filtering: {fehler} Segments decided so far are stored; rerun the filter to resume.",
        "de": "Provider-Fehler beim Relevanzfilter: {fehler} Bereits entschiedene Segmente sind gespeichert; Filter erneut starten, um fortzusetzen.",
    },
    "cli.filter.help": {
        "en": "Run the two-stage relevance filter over all segments",
        "de": "Zweistufigen Relevanzfilter über alle Segmente laufen lassen",
    },
    "cli.args.filter_alle": {
        "en": "Re-evaluate all segments (default: only undecided ones)",
        "de": "Alle Segmente neu bewerten (Standard: nur unentschiedene)",
    },
    "cli.filter.progress": {
        "en": "{done}/{total} segments checked",
        "de": "{done}/{total} Segmente geprüft",
    },
    "cli.filter.done": {
        "en": "Relevance filter finished: {n_relevant} relevant, {n_irrelevant} discarded, {n_fehler} kept after invalid answers (fail-open), {n_uebersprungen} already decided.",
        "de": "Relevanzfilter abgeschlossen: {n_relevant} relevant, {n_irrelevant} verworfen, {n_fehler} nach ungültigen Antworten behalten (fail-open), {n_uebersprungen} bereits entschieden.",
    },

    # --- coding guards ----------------------------------------------------
    "error.coding.filter_ausstehend": {
        "en": "The relevance filter is enabled, but {n} segments are still undecided. Run 'kodiak filter' first (or use the filter card in the dashboard).",
        "de": "Der Relevanzfilter ist aktiviert, aber {n} Segmente sind noch unentschieden. Zuerst ‚kodiak filter‘ ausführen (oder die Filter-Karte im Dashboard nutzen).",
    },
    "error.coding.keine_relevanten": {
        "en": "The relevance filter discarded every segment — nothing to code.",
        "de": "Der Relevanzfilter hat alle Segmente verworfen — nichts zu codieren.",
    },

    # --- Bundestag importer -----------------------------------------------
    "error.importers.btp.wahlperioden_fehlt": {
        "en": "Parameter 'wahlperioden' (list of election periods, each 19 or higher) is required.",
        "de": "Parameter ‚wahlperioden‘ (Liste von Wahlperioden, jeweils mindestens 19) ist erforderlich.",
    },
    "error.importers.btp.wahlperiode_ungueltig": {
        "en": "Election period '{wert}' is invalid: the structured open-data XML starts with period 19.",
        "de": "Wahlperiode ‚{wert}‘ ist ungültig: Das strukturierte Open-Data-XML beginnt mit Wahlperiode 19.",
    },
    "error.importers.btp.datum_ungueltig": {
        "en": "Parameter '{feld}' is not an ISO date (YYYY-MM-DD): {wert}",
        "de": "Parameter ‚{feld}‘ ist kein ISO-Datum (JJJJ-MM-TT): {wert}",
    },
    "error.importers.btp.xml_ungueltig": {
        "en": "Cannot parse plenary protocol XML '{datei}': {fehler}",
        "de": "Plenarprotokoll-XML ‚{datei}‘ kann nicht gelesen werden: {fehler}",
    },
    "error.importers.btp.download_fehlgeschlagen": {
        "en": "Download from the Bundestag open-data portal failed ({fehler}) and no cached XML exists in daten/eingang/. Check the connection, or place XML files there and set 'offline: true'.",
        "de": "Download vom Open-Data-Portal des Bundestags fehlgeschlagen ({fehler}) und kein zwischengespeichertes XML in daten/eingang/ vorhanden. Verbindung prüfen oder XML-Dateien dort ablegen und ‚offline: true‘ setzen.",
    },
    "error.importers.btp.keine_dateien": {
        "en": "No plenary protocol XML found: nothing was downloaded and daten/eingang/ contains no matching files.",
        "de": "Kein Plenarprotokoll-XML gefunden: Es wurde nichts heruntergeladen und daten/eingang/ enthält keine passenden Dateien.",
    },

    # --- review / _relevanz -----------------------------------------------
    "ui.review.relevanz_frage": {
        "en": "Is this segment relevant to the research question?",
        "de": "Ist dieses Segment für die Untersuchungsfrage relevant?",
    },
    "ui.review.relevanz_hinweis": {
        "en": "Answer this first — the category questions appear only for relevant segments.",
        "de": "Zuerst beantworten — die Kategorienfragen erscheinen nur bei relevanten Segmenten.",
    },
    "ui.review.relevanz_ja": {"en": "Relevant", "de": "Relevant"},
    "ui.review.relevanz_nein": {"en": "Not relevant", "de": "Nicht relevant"},
    "error.review.relevanz_wert": {
        "en": "Column '_relevanz' contains an invalid value '{wert}' (allowed: ja/nein, yes/no, 1/0).",
        "de": "Spalte ‚_relevanz‘ enthält einen ungültigen Wert ‚{wert}‘ (erlaubt: ja/nein, yes/no, 1/0).",
    },
    "error.review.relevanz_fehlt": {
        "en": "Row {zeile}: '_relevanz' is required for stratum 'gefiltert' rows.",
        "de": "Zeile {zeile}: ‚_relevanz‘ ist für Zeilen des Stratums ‚gefiltert‘ erforderlich.",
    },
    "error.review.variablen_bei_nein": {
        "en": "Row {zeile}: variable cells must be empty when '_relevanz' is 'nein'.",
        "de": "Zeile {zeile}: Variablenfelder müssen leer sein, wenn ‚_relevanz‘ ‚nein‘ ist.",
    },

    # --- dashboard filter card --------------------------------------------
    "ui.dashboard.card_filter.title": {
        "en": "Relevance filter",
        "de": "Relevanzfilter",
    },
    "ui.dashboard.card_filter.desc": {
        "en": "Two-stage filter: keywords and/or a cheap LLM decide which segments get coded.",
        "de": "Zweistufiger Filter: Schlagwörter und/oder ein günstiges LLM entscheiden, welche Segmente codiert werden.",
    },
    "ui.dashboard.card_filter.status": {
        "en": "{relevant} relevant · {irrelevant} discarded · {offen} undecided",
        "de": "{relevant} relevant · {irrelevant} verworfen · {offen} unentschieden",
    },
    "ui.dashboard.card_filter.alle": {
        "en": "Re-evaluate all segments",
        "de": "Alle Segmente neu bewerten",
    },
    "ui.dashboard.card_filter.start": {"en": "Run filter", "de": "Filter starten"},
    "ui.dashboard.card_filter.running": {
        "en": "Filter running…",
        "de": "Filter läuft…",
    },
    "ui.dashboard.card_filter.done": {
        "en": "Filter finished: {n_relevant} relevant, {n_irrelevant} discarded.",
        "de": "Filter abgeschlossen: {n_relevant} relevant, {n_irrelevant} verworfen.",
    },

    # --- wizard/settings (pruefung section) -------------------------------
    "ui.wizard.step6.gefiltert_prozent": {
        "en": "Sample of discarded segments (%)",
        "de": "Stichprobe verworfener Segmente (%)",
    },
    "ui.wizard.step6.gefiltert_min_n": {
        "en": "Minimum discarded-sample size",
        "de": "Mindestgröße der Verworfenen-Stichprobe",
    },
    "ui.wizard.step6.gefiltert_hilfe": {
        "en": "Humans blindly judge a random sample of discarded segments so the filter's false-negative rate can be estimated.",
        "de": "Menschen beurteilen blind eine Zufallsstichprobe verworfener Segmente, damit die False-Negative-Quote des Filters geschätzt werden kann.",
    },

    # --- analyze / reports (FN + timeseries) ------------------------------
    "cli.analyze.fn_quote": {
        "en": "False-negative estimate of the relevance filter: {quote} ({n_relevant} of {n_bewertet} discarded segments judged relevant; 95 % CI {ci_low}–{ci_high}).",
        "de": "False-Negative-Schätzung des Relevanzfilters: {quote} ({n_relevant} von {n_bewertet} verworfenen Segmenten als relevant beurteilt; 95-%-KI {ci_low}–{ci_high}).",
    },
    "report.fn_titel": {
        "en": "Relevance-filter validation",
        "de": "Validierung des Relevanzfilters",
    },
    "report.fn_schaetzung": {
        "en": "False-negative estimate: {quote} of the discarded segments were judged relevant by human coders ({n_relevant} of {n_bewertet}; 95 % CI {ci_low}–{ci_high}; {n_codierer} coder(s), sample of {n_stichprobe} from {n_verworfen} discarded segments).",
        "de": "False-Negative-Schätzung: {quote} der verworfenen Segmente wurden von menschlichen Codierern als relevant beurteilt ({n_relevant} von {n_bewertet}; 95-%-KI {ci_low}–{ci_high}; {n_codierer} Codierer, Stichprobe von {n_stichprobe} aus {n_verworfen} verworfenen Segmenten).",
    },
    "workflow.analyze.warn_undatiert": {
        "en": "{n} segments have no usable date and were excluded from the time series.",
        "de": "{n} Segmente ohne verwertbares Datum wurden aus der Zeitreihe ausgeschlossen.",
    },
    "workflow.analyze.warn_reihe_fehlt": {
        "en": "External series '{name}': file '{datei}' not found — column skipped.",
        "de": "Externe Reihe ‚{name}‘: Datei ‚{datei}‘ nicht gefunden — Spalte übersprungen.",
    },
    "error.aggregate.reihe_format": {
        "en": "External series '{name}': expected columns 'datum,wert' in '{datei}'.",
        "de": "Externe Reihe ‚{name}‘: erwartet Spalten ‚datum,wert‘ in ‚{datei}‘.",
    },

    # --- results page -----------------------------------------------------
    "ui.results.zeitreihe": {"en": "Time series (CSV)", "de": "Zeitreihe (CSV)"},
    "ui.results.methodenbericht": {
        "en": "Methods report (Markdown)",
        "de": "Methodenbericht (Markdown)",
    },

    # --- methods report (report.methode.*) --------------------------------
    "report.methode.titel": {"en": "Methods report", "de": "Methodenbericht"},
    "report.methode.generiert": {
        "en": "Auto-generated by kodiak on {datum}. Every figure is traceable to raw responses in the project database and in ergebnisse/log/.",
        "de": "Automatisch erzeugt von kodiak am {datum}. Jede Zahl ist bis zu den Rohantworten in der Projektdatenbank und in ergebnisse/log/ rückverfolgbar.",
    },
    "report.methode.h_daten": {
        "en": "Data source and corpus",
        "de": "Datenquelle und Korpus",
    },
    "report.methode.daten_quelle": {
        "en": "Importer: {importer}",
        "de": "Importer: {importer}",
    },
    "report.methode.daten_params": {
        "en": "Import parameters: {params}",
        "de": "Import-Parameter: {params}",
    },
    "report.methode.daten_zeitraum": {
        "en": "Import period (first/last document added): {von} – {bis}",
        "de": "Importzeitraum (erstes/letztes Dokument angelegt): {von} – {bis}",
    },
    "report.methode.daten_n": {
        "en": "{n_dokumente} documents, {n_segmente} segments (segmentation: {strategie}).",
        "de": "{n_dokumente} Dokumente, {n_segmente} Segmente (Segmentierung: {strategie}).",
    },
    "report.methode.h_filter": {"en": "Relevance filter", "de": "Relevanzfilter"},
    "report.methode.filter_inaktiv": {
        "en": "No relevance filter was used; every segment was coded.",
        "de": "Es wurde kein Relevanzfilter eingesetzt; alle Segmente wurden codiert.",
    },
    "report.methode.filter_aktiv": {
        "en": "Two-stage relevance filter (method: {methode}). {n_relevant} of {n_gesamt} segments were kept ({quote}); {n_irrelevant} were discarded.",
        "de": "Zweistufiger Relevanzfilter (Methode: {methode}). {n_relevant} von {n_gesamt} Segmenten wurden behalten ({quote}); {n_irrelevant} wurden verworfen.",
    },
    "report.methode.filter_schlagwoerter": {
        "en": "Keywords: {liste}",
        "de": "Schlagwörter: {liste}",
    },
    "report.methode.filter_modell": {
        "en": "Confirmation model: {modell}",
        "de": "Bestätigungsmodell: {modell}",
    },
    "report.methode.h_modelle": {"en": "Coders (models)", "de": "Codierer (Modelle)"},
    "report.methode.mod_name": {"en": "Name", "de": "Name"},
    "report.methode.mod_provider": {"en": "Provider", "de": "Provider"},
    "report.methode.mod_id": {"en": "Model ID", "de": "Modell-ID"},
    "report.methode.mod_params": {"en": "Parameters", "de": "Parameter"},
    "report.methode.mod_runs": {
        "en": "Runs (period, status)",
        "de": "Läufe (Zeitraum, Status)",
    },
    "report.methode.h_prompts": {"en": "Prompt versions", "de": "Prompt-Versionen"},
    "report.methode.prompts_hinweis": {
        "en": "All prompt/codebook versions that were ever coded with are listed, including pilot iterations — this documents the search process and counters selective reporting.",
        "de": "Alle Prompt-/Codebuch-Versionen, mit denen jemals codiert wurde, sind aufgeführt, einschließlich Pilot-Iterationen — das dokumentiert den Suchprozess und beugt selektivem Berichten vor.",
    },
    "report.methode.prompt_aktiv": {"en": "active", "de": "aktiv"},
    "report.methode.h_codierung": {"en": "Coding procedure", "de": "Codierverfahren"},
    "report.methode.codierung_text": {
        "en": "Each segment was coded independently by every active model (k = {k} repetition(s) per segment and variable). Every answer was validated: JSON schema, allowed categories, and a literal quote check against the segment. Invalid answers received one retry and were otherwise stored as invalid and excluded from all analyses.",
        "de": "Jedes Segment wurde von jedem aktiven Modell unabhängig codiert (k = {k} Wiederholung(en) pro Segment und Variable). Jede Antwort wurde validiert: JSON-Schema, erlaubte Kategorien und wörtlicher Beleg-Check gegen das Segment. Ungültige Antworten erhielten einen Wiederholungsversuch und wurden andernfalls als ungültig gespeichert und aus allen Auswertungen ausgeschlossen.",
    },
    "report.methode.h_stichprobe": {
        "en": "Manual review sample",
        "de": "Manuelle Prüfstichprobe",
    },
    "report.methode.stichprobe_design": {
        "en": "Stratified random sample over time: {n_zufall} segments ({p_zufall} of the coded population; configured: {prozent} %, minimum {min_n}).",
        "de": "Geschichtete Zufallsstichprobe über den Zeitraum: {n_zufall} Segmente ({p_zufall} der codierten Population; konfiguriert: {prozent} %, Minimum {min_n}).",
    },
    "report.methode.stichprobe_dissens": {
        "en": "Additionally {n_dissens} disagreement cases (separate stratum; diagnostic only, never part of a reportable value).",
        "de": "Zusätzlich {n_dissens} Dissens-Fälle (eigenes Stratum; nur diagnostisch, nie Teil eines berichtbaren Werts).",
    },
    "report.methode.stichprobe_gefiltert": {
        "en": "Additionally {n_gefiltert} discarded segments ({p_gefiltert} of the discarded population) for the false-negative estimate.",
        "de": "Zusätzlich {n_gefiltert} verworfene Segmente ({p_gefiltert} der verworfenen Population) für die False-Negative-Schätzung.",
    },
    "report.methode.stichprobe_fehlt": {
        "en": "No review sample has been drawn yet.",
        "de": "Es wurde noch keine Prüfstichprobe gezogen.",
    },
    "report.methode.h_reliabilitaet": {"en": "Reliability", "de": "Reliabilität"},
    "report.methode.rel_hinweis": {
        "en": "The primary reportable figure is human×LLM agreement on the random sample. Agreement between LLMs is reported strictly as consistency between models — correlated errors mean it must never be read as evidence of validity.",
        "de": "Die primäre berichtbare Kennzahl ist die Mensch×LLM-Übereinstimmung auf der Zufallsstichprobe. Übereinstimmung zwischen LLMs wird ausschließlich als Konsistenz zwischen Modellen berichtet — wegen korrelierter Fehler darf sie nie als Validitätsnachweis gelesen werden.",
    },
    "report.methode.h_invalid": {
        "en": "Invalid-answer rates",
        "de": "Quoten ungültiger Antworten",
    },
    "report.methode.h_zeitreihe": {"en": "Time aggregation", "de": "Zeitaggregation"},
    "report.methode.zeitreihe_text": {
        "en": "Codings were aggregated per {zeiteinheit} (consensus per segment: mode for nominal, median for ordinal variables); salience = share of relevant segments per period. External series merged: {reihen}.",
        "de": "Codierungen wurden pro {zeiteinheit} aggregiert (Konsens pro Segment: Modus bei nominalen, Median bei ordinalen Variablen); Salienz = Anteil relevanter Segmente pro Zeiteinheit. Zusammengeführte externe Reihen: {reihen}.",
    },
    "report.methode.zeitreihe_keine": {
        "en": "No time aggregation was configured.",
        "de": "Es wurde keine Zeitaggregation konfiguriert.",
    },
    "report.methode.h_datenschutz": {"en": "Data protection", "de": "Datenschutz"},
    "report.methode.datenschutz_text": {
        "en": "During coding, segment texts (and, where enabled, shortened document context) were transmitted to the following providers: {liste}. Local models (Ollama, mock) process data only on the local machine.",
        "de": "Bei der Codierung wurden Segmenttexte (und, wo aktiviert, gekürzter Dokumentkontext) an folgende Anbieter übermittelt: {liste}. Lokale Modelle (Ollama, Mock) verarbeiten Daten ausschließlich auf dem lokalen Rechner.",
    },
    "report.methode.h_repro": {"en": "Reproducibility", "de": "Reproduzierbarkeit"},
    "report.methode.repro_text": {
        "en": "Temperature, seed and all model parameters per coder are recorded in the table above and in the project database (coders.params_json). Raw responses as well as config and codebook snapshots are archived under ergebnisse/log/.",
        "de": "Temperature, Seed und alle Modellparameter pro Codierer sind in der Tabelle oben und in der Projektdatenbank (coders.params_json) festgehalten. Rohantworten sowie Config- und Codebuch-Snapshots sind unter ergebnisse/log/ archiviert.",
    },
    "report.methode.repro_ollama": {
        "en": "Ollama model {name}: digest {digest}, quantization {quant}.",
        "de": "Ollama-Modell {name}: Digest {digest}, Quantisierung {quant}.",
    },
    "report.methode.h_limitationen": {"en": "Limitations", "de": "Limitationen"},
    "report.methode.lim_1": {
        "en": "LLMs are not perfectly deterministic even at temperature 0; repeated runs can differ slightly. Repetitions (k > 1) make intra-coder consistency measurable.",
        "de": "LLMs sind auch bei Temperature 0 nicht perfekt deterministisch; wiederholte Läufe können leicht abweichen. Wiederholungen (k > 1) machen Intra-Coder-Konsistenz messbar.",
    },
    "report.methode.lim_2": {
        "en": "Errors of different LLMs are correlated (shared training data and failure modes); agreement between models must not be read as validity.",
        "de": "Fehler verschiedener LLMs sind korreliert (geteilte Trainingsdaten und Fehlermuster); Übereinstimmung zwischen Modellen darf nicht als Validität gelesen werden.",
    },
    "report.methode.lim_3": {
        "en": "Training-data contamination cannot be ruled out: models may have seen the analyzed texts or commentary about them during training.",
        "de": "Trainingsdaten-Kontamination ist nicht auszuschließen: Modelle können die untersuchten Texte oder Kommentare dazu im Training gesehen haben.",
    },
    "report.methode.lim_4": {
        "en": "LLM-coded variables carry non-classical measurement error; downstream analyses should account for it (e.g. design-based supervised learning, DSL).",
        "de": "LLM-codierte Variablen tragen nicht-klassischen Messfehler; nachgelagerte Analysen sollten ihn berücksichtigen (z. B. design-based supervised learning, DSL).",
    },
    "report.methode.lim_5": {
        "en": "API-hosted models can be changed or shut down without notice; for publication-critical runs prefer open, locally versioned models and keep a validated open-weight backup model.",
        "de": "API-Modelle können unangekündigt verändert oder abgeschaltet werden; für publikationskritische Läufe offene, lokal versionierte Modelle bevorzugen und ein mitvalidiertes Open-Weight-Backup-Modell pflegen.",
    },

    # =====================================================================
    # GROUP E — M5 strings (M5_CONTRACT §7, verbatim)
    # =====================================================================

    # --- cli.py: cmd_code pre-run cost estimate (WP-C, §2.2) --------------
    "cli.code.cost_header": {
        "en": "Estimated cost before start ({n_segments} segments):",
        "de": "Geschätzte Kosten vor dem Start ({n_segments} Segmente):",
    },
    "cli.code.cost_row": {
        "en": "  {model}: ~{eur} EUR",
        "de": "  {model}: ~{eur} EUR",
    },
    "cli.code.cost_row_unknown": {
        "en": "  {model}: unknown (no prices configured)",
        "de": "  {model}: unbekannt (keine Preise konfiguriert)",
    },
    "cli.code.cost_total": {
        "en": "  Total: ~{eur} EUR",
        "de": "  Gesamt: ~{eur} EUR",
    },
    "cli.args.trotzdem": {
        "en": "Start even if the estimated cost exceeds the cost limit",
        "de": "Auch starten, wenn die geschätzten Kosten das Kostenlimit überschreiten",
    },
    "cli.code.cost_limit_abort": {
        "en": "Estimated cost (~{eur} EUR) exceeds the cost limit ({limit} EUR). Raise codierung.kostenlimit_eur in config.yaml or run with --trotzdem.",
        "de": "Geschätzte Kosten (~{eur} EUR) überschreiten das Kostenlimit ({limit} EUR). Erhöhe codierung.kostenlimit_eur in config.yaml oder starte mit --trotzdem.",
    },
    "warn.coding.usage_missing_estimated": {
        "en": "Model '{model}' returned no token usage; cost is estimated (characters/4) so the cost limit stays active.",
        "de": "Modell '{model}' lieferte keine Token-Nutzung; Kosten werden geschätzt (Zeichen/4), damit das Kostenlimit aktiv bleibt.",
    },

    # --- importers/txt_folder.py + docx_folder.py (WP-A, §1) --------------
    "error.folder_import.ordner_fehlt": {
        "en": "Folder not found: {pfad}",
        "de": "Ordner nicht gefunden: {pfad}",
    },
    "error.folder_import.keine_dateien": {
        "en": "No files matching '{muster}' found in {pfad}",
        "de": "Keine Dateien mit Muster '{muster}' in {pfad} gefunden",
    },
    "error.folder_import.lesefehler": {
        "en": "Could not read {datei}: {grund}",
        "de": "Datei {datei} konnte nicht gelesen werden: {grund}",
    },
    "error.folder_import.metadaten_fehlt": {
        "en": "Metadata CSV not found: {pfad}",
        "de": "Metadaten-CSV nicht gefunden: {pfad}",
    },
    "error.folder_import.metadaten_unlesbar": {
        "en": "Metadata CSV could not be read: {datei}: {grund}",
        "de": "Metadaten-CSV konnte nicht gelesen werden: {datei}: {grund}",
    },
    "error.folder_import.metadaten_spalte_fehlt": {
        "en": "Metadata CSV {datei} is missing the required column '{spalte}'",
        "de": "In der Metadaten-CSV {datei} fehlt die Pflichtspalte '{spalte}'",
    },
    "error.folder_import.datum_ungueltig": {
        "en": "Invalid date '{wert}' for {datei} (expected YYYY-MM-DD)",
        "de": "Ungültiges Datum '{wert}' für {datei} (erwartet JJJJ-MM-TT)",
    },
    "error.folder_import.regex_ungueltig": {
        "en": "datum_regex must contain the named groups 'jahr', 'monat' and 'tag': {regex}",
        "de": "datum_regex muss die benannten Gruppen 'jahr', 'monat' und 'tag' enthalten: {regex}",
    },
    # Wizard step-2 importer captions (consumed by forms.py alongside
    # ui.wizard.step2.importer_generic_csv; named to match that pattern, NOT
    # the §7 draft's ui.wizard.importer_desc_* — see WP-I report).
    "ui.wizard.step2.importer_txt_folder": {
        "en": "Text files from a folder — one file per document",
        "de": "Textdateien aus einem Ordner — eine Datei pro Dokument",
    },
    "ui.wizard.step2.importer_docx_folder": {
        "en": "Word documents (.docx) from a folder — one file per document",
        "de": "Word-Dokumente (.docx) aus einem Ordner — eine Datei pro Dokument",
    },

    # --- cli.py: stability subcommand (WP-B1, §4.5) -----------------------
    "cli.stability.help": {
        "en": "Prompt stability module: code a subsample with paraphrased prompts (diagnostic)",
        "de": "Prompt-Stabilitätsmodul: codiert ein Subsample mit paraphrasierten Prompts (diagnostisch)",
    },
    "cli.args.stability_n": {
        "en": "Subsample size (default: stabilitaet.subsample_n)",
        "de": "Größe des Subsamples (Default: stabilitaet.subsample_n)",
    },
    "cli.args.nur_erzeugen": {
        "en": "Only generate the paraphrase file, do not code",
        "de": "Nur die Paraphrasen-Datei erzeugen, nicht codieren",
    },
    "cli.stability.paraphrases_generated": {
        "en": "Generated {n} paraphrases -> {pfad} (editable; re-run to use edited versions)",
        "de": "{n} Paraphrasen erzeugt -> {pfad} (editierbar; erneut ausführen, um bearbeitete Fassungen zu nutzen)",
    },
    "cli.stability.paraphrases_loaded": {
        "en": "Loaded {n} paraphrases from {pfad}",
        "de": "{n} Paraphrasen aus {pfad} geladen",
    },
    "cli.stability.sample_info": {
        "en": "Coding a subsample of {n} segments with {v} prompt variants per model",
        "de": "Codiere Subsample von {n} Segmenten mit {v} Prompt-Varianten je Modell",
    },
    "cli.stability.result_header": {
        "en": "Inter-prompt reliability (diagnostic, not a validity claim):",
        "de": "Inter-Prompt-Reliabilität (diagnostisch, kein Validitätsnachweis):",
    },
    "cli.stability.result_row": {
        "en": "  {model} / {variable}: alpha={alpha} (n={n_units}, variants={n_varianten})",
        "de": "  {model} / {variable}: Alpha={alpha} (n={n_units}, Varianten={n_varianten})",
    },
    "cli.stability.result_row_na": {
        "en": "  {model} / {variable}: alpha not computable (n={n_units})",
        "de": "  {model} / {variable}: Alpha nicht berechenbar (n={n_units})",
    },
    "cli.stability.done": {
        "en": "Stability results written to {pfad}",
        "de": "Stabilitätsergebnisse geschrieben nach {pfad}",
    },

    # --- stability errors (WP-B1, §4.3) -----------------------------------
    "error.stability.keine_segmente": {
        "en": "No segments available for the stability subsample. Run import and segment first; with an active relevance filter, run filter first.",
        "de": "Keine Segmente für das Stabilitäts-Subsample verfügbar. Erst import und segment ausführen; bei aktivem Relevanzfilter zuerst filter.",
    },
    # Note: {{kontext}} / {{codebuch}} / {{schema}} are literal placeholder
    # names shown to the user — doubled so str.format renders single braces.
    "error.stability.paraphrase_ungueltig": {
        "en": "Paraphrase {index} is invalid: it must contain the placeholders {{kontext}}, {{codebuch}} and {{schema}} exactly once each",
        "de": "Paraphrase {index} ist ungültig: sie muss die Platzhalter {{kontext}}, {{codebuch}} und {{schema}} jeweils genau einmal enthalten",
    },
    "error.stability.erzeugung_fehlgeschlagen": {
        "en": "Paraphrase generation failed: {grund}",
        "de": "Paraphrasen-Erzeugung fehlgeschlagen: {grund}",
    },
    "error.stability.datei_ungueltig": {
        "en": "Paraphrase file {pfad} is invalid: {grund}",
        "de": "Paraphrasen-Datei {pfad} ist ungültig: {grund}",
    },

    # --- stability in reliability report (WP-B1, §4.4) --------------------
    "report.stab.titel": {
        "en": "Prompt stability (diagnostic)",
        "de": "Prompt-Stabilität (diagnostisch)",
    },
    "report.stab.hinweis": {
        "en": "Krippendorff's alpha across prompt paraphrases (inter-prompt reliability, cf. Barrie, Palaiologou & Törnberg 2024). Diagnostic only — not evidence of validity or of the reliability of the coded data.",
        "de": "Krippendorff's Alpha über Prompt-Paraphrasen (Inter-Prompt-Reliabilität, vgl. Barrie, Palaiologou & Törnberg 2024). Rein diagnostisch — kein Nachweis von Validität oder Reliabilität der codierten Daten.",
    },
    "report.stab.meta": {
        "en": "{v} prompt variants (original + {p} paraphrases), subsample of {n} segments, seed {seed}.",
        "de": "{v} Prompt-Varianten (Original + {p} Paraphrasen), Subsample von {n} Segmenten, Seed {seed}.",
    },
    "report.stab.spalte_modell": {"en": "Model", "de": "Modell"},
    "report.stab.spalte_variable": {"en": "Variable", "de": "Variable"},
    "report.stab.spalte_alpha": {
        "en": "Alpha (across prompts)",
        "de": "Alpha (über Prompts)",
    },
    "report.stab.spalte_n": {"en": "n segments", "de": "n Segmente"},
    "report.stab.spalte_varianten": {"en": "Prompt variants", "de": "Prompt-Varianten"},

    # --- stability in methods report (WP-B1, §4.4) ------------------------
    # NB: the methodenbericht template uses the report.methode.* prefix; these
    # mb.stab.* keys are kept as specified in §7 (reported to WP-B1).
    "mb.stab.titel": {
        "en": "Prompt stability (diagnostic)",
        "de": "Prompt-Stabilität (diagnostisch)",
    },
    "mb.stab.text": {
        "en": "The system prompt scaffold was paraphrased {p} times (codebook definitions, categories, distinction rules and anchor examples unchanged verbatim). A random subsample of {n} segments was coded with each prompt variant by every active model; Krippendorff's alpha across the variants measures inter-prompt reliability (Barrie, Palaiologou & Törnberg 2024). These values are diagnostic and are not evidence of validity or of the reliability of the coded data.",
        "de": "Das System-Prompt-Gerüst wurde {p}-mal paraphrasiert (Codebuch-Definitionen, Kategorien, Abgrenzungsregeln und Ankerbeispiele blieben wörtlich unverändert). Ein Zufalls-Subsample von {n} Segmenten wurde mit jeder Prompt-Variante von jedem aktiven Modell codiert; Krippendorff's Alpha über die Varianten misst die Inter-Prompt-Reliabilität (Barrie, Palaiologou & Törnberg 2024). Diese Werte sind diagnostisch und kein Nachweis von Validität oder Reliabilität der codierten Daten.",
    },

    # --- ui/advanced.py: "Advanced" page (WP-B2, §5) ----------------------
    "ui.sidebar.nav_advanced": {"en": "Advanced", "de": "Erweitert"},
    "ui.pages.advanced": {"en": "Advanced", "de": "Erweitert"},
    "ui.advanced.title": {"en": "Advanced", "de": "Erweitert"},
    "ui.advanced.stab_titel": {
        "en": "Prompt stability module",
        "de": "Prompt-Stabilitätsmodul",
    },
    "ui.advanced.stab_intro": {
        "en": "Codes a random subsample with paraphrased system prompts and computes Krippendorff's alpha across the paraphrases (inter-prompt reliability). Diagnostic only — not part of the standard workflow and not a validity claim. Codebook definitions, categories, distinction rules and anchor examples stay verbatim.",
        "de": "Codiert ein Zufalls-Subsample mit paraphrasierten System-Prompts und berechnet Krippendorff's Alpha über die Paraphrasen (Inter-Prompt-Reliabilität). Rein diagnostisch — kein Teil des Standard-Workflows und kein Validitätsnachweis. Codebuch-Definitionen, Kategorien, Abgrenzungsregeln und Ankerbeispiele bleiben wörtlich unverändert.",
    },
    "ui.advanced.stab_n_label": {"en": "Subsample size", "de": "Subsample-Größe"},
    "ui.advanced.stab_mock": {
        "en": "Use mock LLM (test run)",
        "de": "Mock-LLM verwenden (Testlauf)",
    },
    "ui.advanced.stab_generate": {
        "en": "Generate paraphrases",
        "de": "Paraphrasen erzeugen",
    },
    "ui.advanced.stab_regenerate": {
        "en": "Regenerate paraphrases",
        "de": "Paraphrasen neu erzeugen",
    },
    "ui.advanced.stab_paraphrase_label": {
        "en": "Paraphrase {i}",
        "de": "Paraphrase {i}",
    },
    "ui.advanced.stab_save": {"en": "Save paraphrases", "de": "Paraphrasen speichern"},
    "ui.advanced.stab_saved": {
        "en": "Paraphrases saved to {pfad}",
        "de": "Paraphrasen gespeichert unter {pfad}",
    },
    "ui.advanced.stab_start": {
        "en": "Start stability run",
        "de": "Stabilitätslauf starten",
    },
    "ui.advanced.stab_running": {
        "en": "Stability run in progress ...",
        "de": "Stabilitätslauf läuft ...",
    },
    "ui.advanced.stab_done": {
        "en": "Stability run finished. Results appear in the reliability report after the next analyze run.",
        "de": "Stabilitätslauf abgeschlossen. Die Ergebnisse erscheinen nach dem nächsten Analyze-Lauf im Reliabilitätsbericht.",
    },
    "ui.advanced.stab_result_titel": {
        "en": "Inter-prompt reliability (diagnostic)",
        "de": "Inter-Prompt-Reliabilität (diagnostisch)",
    },
    "ui.advanced.stab_no_paraphrases": {
        "en": "No paraphrase file yet — generate paraphrases first.",
        "de": "Noch keine Paraphrasen-Datei — erzeuge zuerst Paraphrasen.",
    },
    # {{kontext}} / {{codebuch}} / {{schema}} are literal, doubled for format().
    "ui.advanced.stab_edit_hint": {
        "en": "You can edit the paraphrases before the run; the placeholders {{kontext}}, {{codebuch}} and {{schema}} must remain.",
        "de": "Die Paraphrasen können vor dem Lauf bearbeitet werden; die Platzhalter {{kontext}}, {{codebuch}} und {{schema}} müssen erhalten bleiben.",
    },
}


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def set_language(lang: str) -> None:
    """Set the active language. Unsupported or ``None`` falls back to the
    default language and never raises."""
    global _current_language
    _current_language = lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def get_language() -> str:
    """Return the currently active language code."""
    return _current_language


def t(key: str, /, **params: object) -> str:
    """Translate ``key`` into the active language and format it with ``params``.

    Unknown keys return a visible sentinel ``⟪key⟫`` and never raise (params are
    ignored). A missing language entry falls back to English.
    """
    entry = CATALOG.get(key)
    if entry is None:
        return f"⟪{key}⟫"
    text = entry.get(get_language()) or entry.get("en")
    if not text:
        return f"⟪{key}⟫"
    return text.format(**params)
