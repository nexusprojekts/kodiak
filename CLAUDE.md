# CLAUDE.md — Arbeitsanweisungen für dieses Repository

## Was dieses Projekt ist

**kodiak**: Lokales Open-Source-Tool für LLM-gestützte qualitative Massenanalyse. Große Textkorpora werden nach einem Codebuch von mehreren LLMs parallel codiert (beliebige OpenAI-kompatible APIs + Ollama); das Tool validiert jede Codierung (wörtliche Belegstellen), berechnet Intercoder-Reliabilität (Krippendorff's Alpha, auch gegen manuelle Gegensamples) und exportiert dokumentierte Datensätze plus HTML-Reports.

**Maßgebliches Dokument: `docs/PROJEKTPLAN.md`** — enthält Architektur, Datenmodell, Config-Formate, alle Workflow-Details, Edge Cases und Akzeptanzkriterien. Bei Fragen zuerst dort nachlesen. Bei Widersprüchen zwischen Code und Plan gilt der Plan, es sei denn, eine Abweichung ist hier unter „Entscheidungen" dokumentiert.

## Arbeitsstand (bei jedem Milestone-Abschluss aktualisieren)

- [ ] M1 — Kern ohne UI (db, config, generic_csv, Segmentierung, Codierung, Alpha, Export, CLI)
- [ ] M2 — Streamlit-UI (Onboarding-Wizard, Dashboard, Verbindungstests)
- [ ] M3 — Blindcodierungs-UI, HTML-Reports, Pilotmodus
- [ ] M4 — bundestag_opendata-Importer, Relevanzfilter, Zeitaggregation, Methodenbericht
- [ ] M5 — Tests, Kostenschätzung, weitere Importer, README mit Screenshots, Lizenz

Aktueller Stand: **Scaffold** — Struktur, Plan, Beispiele und Stubs vorhanden, noch keine Implementierung.

## Konventionen

- Python ≥ 3.11; Abhängigkeiten nur in `requirements.txt` (vor Release pinnen)
- UI-Texte und Nutzer-Doku: **Deutsch**. Code, Kommentare, Docstrings, Commit-Messages: **Englisch**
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
python -m kodiak.cli --help            # CLI (import|segment|code|review|analyze)
pytest                                 # Tests
```

## Definition of Done

Ein Milestone ist fertig, wenn die zugehörigen Akzeptanzkriterien aus Plan §15 erfüllt sind und `pytest` grün ist. Für M1 zusätzlich: kompletter Durchlauf auf `examples/` mit Mock-LLM erzeugt `datensatz.csv` und einen Alpha-Wert.

## Niemals

- `.env`, `projekte/` oder echte API-Keys committen (`.gitignore` beachten)
- Beispieldaten mit realen personenbezogenen Daten oder echten Zitaten realer Personen anlegen
- Reliabilitätswerte aus Dissens-Samples als berichtbare Werte ausgeben (nur Zufallsstichprobe ist berichtbar, Plan §8.7)
- Breaking Changes am DB-Schema ohne Migrationsnotiz in dieser Datei

## Mitwirkende

- Noah Schmidt (Owner)
- Yannick Diehl — GitHub: @YannickDiehl

## Entscheidungen (Log)

- 2026-07-02: Scaffold erstellt; Stack festgelegt (Streamlit, LiteLLM, SQLite, krippendorff, pydantic, Jinja2) — Begründung im Plan §3.
