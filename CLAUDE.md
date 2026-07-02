# CLAUDE.md — Arbeitsanweisungen für dieses Repository

## Was dieses Projekt ist

**kodiak**: Lokales Open-Source-Tool für LLM-gestützte qualitative Massenanalyse. Große Textkorpora werden nach einem Codebuch von mehreren LLMs parallel codiert (beliebige OpenAI-kompatible APIs + Ollama); das Tool validiert jede Codierung (wörtliche Belegstellen), berechnet Intercoder-Reliabilität (Krippendorff's Alpha, auch gegen manuelle Gegensamples) und exportiert dokumentierte Datensätze plus HTML-Reports.

**Maßgebliches Dokument: `docs/PROJEKTPLAN.md`** — enthält Architektur, Datenmodell, Config-Formate, alle Workflow-Details, Edge Cases und Akzeptanzkriterien. Bei Fragen zuerst dort nachlesen. Bei Widersprüchen zwischen Code und Plan gilt der Plan, es sei denn, eine Abweichung ist hier unter „Entscheidungen" dokumentiert.

## Arbeitsstand (bei jedem Milestone-Abschluss aktualisieren)

- [x] M1 — Kern ohne UI (db, config, generic_csv, Segmentierung, Codierung, Alpha, Export, CLI) — 2026-07-02
- [ ] M2 — Streamlit-UI (Onboarding-Wizard, Dashboard, Verbindungstests)
- [ ] M3 — Blindcodierungs-UI, HTML-Reports, Pilotmodus
- [ ] M4 — bundestag_opendata-Importer, Relevanzfilter, Zeitaggregation, Methodenbericht
- [ ] M5 — Tests, Kostenschätzung, weitere Importer, README mit Screenshots, Lizenz

Aktueller Stand: **M1 abgeschlossen** — kompletter Kern-Workflow per CLI nutzbar (import → segment → code → review → analyze), 209 Tests grün, End-to-End-Lauf mit Mock-LLM auf `examples/` erzeugt alle M1-Outputs. Interface-Contract inkl. Review-Nachträgen: `docs/dev/M1_CONTRACT.md`. Als Nächstes: M2.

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
- 2026-07-02 (M1): CLI mit stdlib `argparse` (kein typer/click — keine neue Abhängigkeit).
- 2026-07-02 (M1): Parquet-Export auf M5 verschoben (kein pyarrow in requirements; Plan §13 nennt für M1 nur CSV).
- 2026-07-02 (M1): `review` in M1 als CSV-Workflow (Stichprobe → `pruefliste.csv` mit `stratum`-Spalte, Import ausgefüllter Listen, `--ersetzen` für Korrekturen); Blindcodierungs-UI folgt in M3. Berichtbar/diagnostisch läuft über die `stratum`-Spalte, keine Schema-Änderung.
- 2026-07-02 (M1): Provider-/Netzwerkfehler erzeugen **keine** `valid=false`-Zeilen — der Modell-Lauf pausiert (`runs.status='error'`, deutsche Meldung, Exit 1), Resume füllt die Lücken (Plan §10). Nur Inhaltsfehler (JSON/Wert/Beleg) werden als `valid=false` persistiert.
- 2026-07-02 (M1): `code --mock` codiert unter separater Coder-Identität `<name> (mock)` — Mock-Daten können echte Läufe nie kontaminieren.
- 2026-07-02 (M1): `analyze` löst die Prompt-Version über den Hash des aktiven Codebuchs auf (Fallback: neueste Version, mit Warnung) — wichtig nach Codebuch-Revert.
- 2026-07-02 (M1): Stichprobenziehung mit Largest-Remainder-Verfahren über die Strata (globales Kontingent `round(N·%/100)`, min. 1) — verhindert Kollaps kleiner Monats-Strata.
- 2026-07-02 (M1): Details und weitere verbindliche Nachträge in `docs/dev/M1_CONTRACT.md` §6.
