# CLAUDE.md — Arbeitsanweisungen für dieses Repository

## Was dieses Projekt ist

**kodiak**: Lokales Open-Source-Tool für LLM-gestützte qualitative Massenanalyse. Große Textkorpora werden nach einem Codebuch von mehreren LLMs parallel codiert (beliebige OpenAI-kompatible APIs + Ollama); das Tool validiert jede Codierung (wörtliche Belegstellen), berechnet Intercoder-Reliabilität (Krippendorff's Alpha, auch gegen manuelle Gegensamples) und exportiert dokumentierte Datensätze plus HTML-Reports.

**Maßgebliches Dokument: `docs/PROJEKTPLAN.md`** — enthält Architektur, Datenmodell, Config-Formate, alle Workflow-Details, Edge Cases und Akzeptanzkriterien. Bei Fragen zuerst dort nachlesen. Bei Widersprüchen zwischen Code und Plan gilt der Plan, es sei denn, eine Abweichung ist im Entscheidungslog `docs/dev/ENTSCHEIDUNGEN.md` dokumentiert.

## Arbeitsstand (bei jedem Milestone-Abschluss aktualisieren)

- [x] M1 — Kern ohne UI (db, config, generic_csv, Segmentierung, Codierung, Alpha, Export, CLI) — 2026-07-02
- [x] M2 — Streamlit-UI (Onboarding-Wizard, Dashboard, Verbindungstests) + i18n (Katalog EN/DE, Default EN, M1-Strings migrieren) — 2026-07-05
- [x] M3 — Blindcodierungs-UI (Karten-Flow), HTML-Reports, Pilotmodus (+ Reihenfolge-Test), P/R/F1 + Konfusionsmatrix, stichprobe_min_n, notizen-Tabelle — 2026-07-06
- [x] M4 — bundestag_opendata-Importer, Relevanzfilter inkl. Pflicht-Validierung (stratum=gefiltert), Zeitaggregation, erweiterter Methodenbericht, Repro-Logging (Seed/Ollama-Digest) — 2026-07-06
- [x] M5 — Tests, Kostenschätzung (CLI-Vorschau), txt/docx-Importer, Parquet, Prompt-Stabilitätsmodul, README (bilingual, Screenshots), Publikationsvorbereitung (`docs/PUBLIKATIONSPLAN.md`), Lizenz — 2026-07-06

Aktueller Stand: **M5 abgeschlossen — v1-Featureumfang komplett.** Prompt-Stabilitätsmodul (Plan §8.9): `kodiak/stability.py`, CLI `stability` (`--mock`/`--n`/`--nur-erzeugen`), UI-Seite „Erweitert"; Paraphrasen editierbar in `<projekt>/stabilitaet_paraphrasen.yaml`, jede Variante (Original + Paraphrasen) eigene `prompt_version` → automatisch aus Export/Alpha ausgeschlossen, zusätzlich Fallback-Härtung `latest_prompt_version_id(template_text=…)`; Ergebnisse in `ergebnisse/stabilitaet.json`, von `analyze` nur wenn vorhanden in `reliabilitaet.json` + beide Berichte übernommen, überall als „diagnostisch/Inter-Prompt-Reliabilität" gerahmt. `txt_folder`/`docx_folder`-Importer (gemeinsamer Kern `folder_utils.py`: `datum_regex` mit Named-Groups `jahr`/`monat`/`tag`, `metadaten_csv` mit Vorrang, POSIX-`source_id`; docx ohne Tabellen v1). Parquet-Zwillinge für `datensatz`/`datensatz_wide`/`zeitreihe` (`export_all` → 4 Pfade, Rückgaben bleiben CSV). CLI-Kostenvorschau vor `code` (Summe + pro Modell, „unbekannt" ohne Preise; Pre-Run-Abbruch bei `kostenlimit_eur`-Überschreitung außer `--trotzdem`/`--mock`; Laufzeit-Stopp aus M4 bleibt harte Garantie). Packaging/Publikation Phase 0 vorbereitet: `pyproject.toml` (PyPI-Name `kodiak-qda`, Import-Name `kodiak`, v0.1.0, Console-Script `kodiak`), **`templates/` → `kodiak/templates/`** (Wheel self-contained), requirements gepinnt (inkl. `pyarrow`), `CITATION.cff` (keine `.zenodo.json`!), `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, CI (`.github/workflows/ci.yml`, ubuntu/windows × 3.11/3.12), Issue-Templates, `docs/dev/AI_LOG.md`. Doku: `README.md` = englische Hauptfassung + `README.de.md`, `docs/methode.md`/`.de.md` komplett, 13 echte UI-Screenshots in `docs/assets/screenshots/`; i18n +57 Keys. **625 Tests grün**; Abnahme: CLI-E2E mit Mock (import→segment→`code --mock` mit Kostenblock→`stability --mock` (Alpha 1.000 über 6 Varianten)→analyze; alle §8.8-Outputs inkl. 3×Parquet; `datensatz.csv` exakt 80 Zeilen = Paraphrasen ausgeschlossen; Resume 0 neue Codierungen; DE-Umschaltung geprüft) und Headless-UI-Boot (HTTP 200) bestanden. Contract: `docs/dev/M5_CONTRACT.md` (inkl. §10-Nachträge). **Code-Audit 2026-07-06** (`docs/dev/AUDIT_2026-07-06.md`): 26 bestätigte Funde behoben (u. a. UI-State-Leak/Sprach-Rewrite beim Projektwechsel, `init` aus installiertem Wheel via `kodiak/examples/`, LLM-only-`konsens__*`, Dissens-/Dashboard-PV-Scoping, `seed: null`-Roundtrip, Kostenlimit-Fallback ohne Token-Usage) + 46 dokumentierte Erweiterungsideen; jetzt **664 Tests grün** (inkl. neuem `tests/test_packaging_sync.py`: requirements/pyproject-Sync maschinell geprüft). **Als Nächstes (Owner-Handlungen, `docs/PUBLIKATIONSPLAN.md` Phase 0):** Repo public schalten, PEP-541-Antrag für `kodiak`, Zenodo-Integration, Release 0.1.0 + PyPI (`kodiak-qda`), DOI-Badge aktivieren, CoC-Kontakt ggf. auf E-Mail ändern. Bekannte Kleinigkeiten: `workflow.svg` nur deutsch beschriftet; `review --import-datei` löst relative Pfade gegen das CWD auf. Für kontextlose Weiterarbeit: `docs/dev/SESSION_PROMPT.md`; methodischer Hintergrund in `docs/BELASTBARKEITS_REVIEW.md`; Publikationsfahrplan in `docs/PUBLIKATIONSPLAN.md`.

## Konventionen

- Python ≥ 3.11; Abhängigkeiten nur in `requirements.txt` (seit M5 mit `==` gepinnt; `pyproject.toml` spiegelt sie als Paket-Metadaten — beide synchron halten)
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
python -m kodiak.cli --help            # CLI (import|segment|filter|code|pilot|review|analyze|stability)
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
