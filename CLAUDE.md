# CLAUDE.md — Arbeitsanweisungen für dieses Repository

## Was dieses Projekt ist

**kodiak**: Lokales Open-Source-Tool für LLM-gestützte qualitative Massenanalyse. Große Textkorpora werden nach einem Codebuch von mehreren LLMs parallel codiert (beliebige OpenAI-kompatible APIs + Ollama); das Tool validiert jede Codierung (wörtliche Belegstellen), berechnet Intercoder-Reliabilität (Krippendorff's Alpha, auch gegen manuelle Gegensamples) und exportiert dokumentierte Datensätze plus HTML-Reports.

**Maßgebliches Dokument: `docs/PROJEKTPLAN.md`** — enthält Architektur, Datenmodell, Config-Formate, alle Workflow-Details, Edge Cases und Akzeptanzkriterien. Bei Fragen zuerst dort nachlesen. Bei Widersprüchen zwischen Code und Plan gilt der Plan, es sei denn, eine Abweichung ist im Entscheidungslog `docs/dev/ENTSCHEIDUNGEN.md` dokumentiert.

## Arbeitsstand (bei jedem Milestone-Abschluss aktualisieren)

- [x] M1 — Kern ohne UI (db, config, generic_csv, Segmentierung, Codierung, Alpha, Export, CLI) — 2026-07-02
- [x] M2 — Streamlit-UI (Onboarding-Wizard, Dashboard, Verbindungstests) + i18n (Katalog EN/DE, Default EN, M1-Strings migrieren) — 2026-07-05
- [x] M3 — Blindcodierungs-UI (Karten-Flow), HTML-Reports, Pilotmodus (+ Reihenfolge-Test), P/R/F1 + Konfusionsmatrix, stichprobe_min_n, notizen-Tabelle — 2026-07-06
- [ ] M4 — bundestag_opendata-Importer, Relevanzfilter inkl. Pflicht-Validierung (stratum=gefiltert), Zeitaggregation, erweiterter Methodenbericht, Repro-Logging (Seed/Ollama-Digest)
- [ ] M5 — Tests, Kostenschätzung, weitere Importer, Prompt-Stabilitätsmodul, README (bilingual, Screenshots), Publikationsvorbereitung (`docs/PUBLIKATIONSPLAN.md`), Lizenz

Aktueller Stand: **M3 abgeschlossen** — Prüfung & Reports komplett: Blindcodierungs-UI als geführter Karten-Flow (Seite „Blindcodierung": Codierer-Wahl, deterministisch randomisierte Reihenfolge, Tastatur-Shortcuts, Kommentar/„Unsicher"/„Fund melden" → neue additive Tabelle `notizen`, Pause/Resume aus der DB, strikt ohne Modell-Labels; CSV-Weg bleibt Parallelpfad); Pilotmodus (Seite „Pilot" + CLI `pilot --n/--reihenfolge-test/--mock`: Konsistenz-Alpha, Modell-Konfusion, Dissens-Ansicht nebeneinander; Reihenfolge-Test unter eigener Prompt-Version, dadurch automatisch aus Auswertung/Export ausgeschlossen; Pilot-Codierungen zählen per Resume für den Volllauf); HTML-Reports über `kodiak/reports.py` + `templates/` (`reliabilitaet.html`: Mensch×LLM als primäre Kennzahl, Konfusionsmatrizen + Precision/Recall/F1 pro Kategorie, Paarmatrix, Invalid-Quoten, FN-Hinweis bei aktivem Relevanzfilter; `reports/<dokument>.html`: Einfärbung je Codierer/Variable per Umschalter, Belege in den Codierungs-Details; Seite „Ergebnisse" mit Generierung und Downloads); `stichprobe_min_n` verdrahtet (Umfang = Maximum aus Prozent- und Absolutvorgabe, Warnungen bei voraussichtlich <20 Fällen pro Kategorie und <2 menschlichen Codierern); Mehrfachnennung-Helfer im Codebuch-Editor; i18n-Katalog jetzt 424 Einträge. 371 Tests grün; Abnahme-E2E mit Mock-LLM auf `examples/` (inkl. Pilot→Vollcodierung-Resume-Nachweis, Human-Import mit 2 Codierern, EN/DE-Reportprüfung) und Headless-UI-Boot bestanden. Interface-Contract: `docs/dev/M3_CONTRACT.md` (inkl. §12-Nachträge). Als Nächstes: M4. Für kontextlose Weiterarbeit: Prompt-Vorlage in `docs/dev/SESSION_PROMPT.md`; methodischer Hintergrund der 2026-07-05-Entscheidungen in `docs/BELASTBARKEITS_REVIEW.md`; Publikationsfahrplan in `docs/PUBLIKATIONSPLAN.md`.

## Konventionen

- Python ≥ 3.11; Abhängigkeiten nur in `requirements.txt` (vor Release pinnen)
- Nutzerseitige Texte (UI, CLI-Meldungen, Reports) nur über den i18n-Katalog `kodiak/i18n.py` (seit M2): **Englisch ist Default- und Referenzsprache, Deutsch wird vollständig gepflegt** (`sprache: en|de` + UI-Umschalter). Code, Kommentare, Docstrings, Commit-Messages: **Englisch**. YAML-Config-Schlüssel bleiben v1 deutsch
- Pfade ausschließlich mit `pathlib` (Windows-Kompatibilität ist Pflicht)
- Configs (`config.yaml`, `codebuch.yaml`) werden immer durch pydantic-Modelle in `kodiak/config.py` validiert — nie rohes YAML durchreichen
- **Nichts Projektspezifisches hartcodieren** (keine Skalen, Kategorien, Parteinamen, Datumsannahmen im Code — alles kommt aus der Config)
- Datum optional: Der minimale Pfad (Korpus ohne Datum → codieren → Alpha → Export) darf nie eine Zeitreihen-Einstellung erzwingen
- SQLite-Schema nur über `kodiak/db.py`; UNIQUE-Constraint auf codings (siehe Plan §5) ist der Resume-Mechanismus — nicht entfernen
- Jede LLM-Antwort wird validiert (JSON-Schema, erlaubte Werte, Beleg-Check per normalisiertem Substring-Match); ungültige Codierungen bekommen `valid=false` und fließen nie in die Auswertung

## Befehle

```bash
pip install -r requirements.txt        # Setup
streamlit run app.py                   # UI starten
python -m kodiak.cli --help            # CLI (import|segment|code|pilot|review|analyze; ab M5: stability)
pytest                                 # Tests
```

## Definition of Done

Ein Milestone ist fertig, wenn die zugehörigen Akzeptanzkriterien aus Plan §15 erfüllt sind und `pytest` grün ist. Für M1 zusätzlich: kompletter Durchlauf auf `examples/` mit Mock-LLM erzeugt `datensatz.csv` und einen Alpha-Wert.

## Niemals

- `.env`, `projekte/` oder echte API-Keys committen (`.gitignore` beachten)
- Beispieldaten mit realen personenbezogenen Daten oder echten Zitaten realer Personen anlegen
- Reliabilitätswerte aus Dissens-Samples als berichtbare Werte ausgeben (nur Zufallsstichprobe ist berichtbar, Plan §8.7)
- LLM×LLM-Übereinstimmung als Validitäts- oder Reliabilitätsnachweis ausweisen — immer als „Konsistenz zwischen Modellen" bezeichnen; primäre berichtbare Kennzahl ist Mensch×LLM (Plan §8.7, Entscheidung 2026-07-05)
- Breaking Changes am DB-Schema ohne Migrationsnotiz in `docs/dev/ENTSCHEIDUNGEN.md`

## Mitwirkende

- Noah Schmidt (Owner)
- Yannick Diehl — GitHub: @YannickDiehl

## Entscheidungen

Datiertes Entscheidungslog mit Begründungen und Migrationsnotizen: `docs/dev/ENTSCHEIDUNGEN.md`. Kein Pflicht-Kontext — Plan und diese Datei sind immer auf dem beschlossenen Stand. Nachschlagen nur bei: Widerspruch zwischen Code und Plan (dann gilt die dokumentierte Entscheidung), „Warum"-Fragen, oder bevor eine bestehende Regel geändert wird.
