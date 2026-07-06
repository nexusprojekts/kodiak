# Projektplan: Pipeline für LLM-gestützte qualitative Massenanalyse

Arbeitstitel: **kodiak** (KI-gestützte Dokument-Inhaltsanalyse mit Krippendorff). Name austauschbar.

Dieser Plan ist so geschrieben, dass er ohne weiteren Kontext umgesetzt werden kann.

## 1. Ziel

Ein lokales, kostenloses Open-Source-Werkzeug (Git-Repository), mit dem große Textkorpora nach einem Codebuch von **mehreren LLMs parallel codiert** werden. Die Codierungen sind menschlich nachprüfbar (wörtliche Belegstellen, Begründungen, farbige Markierungen in HTML-Reports). Das Tool berechnet automatisch **Intercoder-Reliabilität** (Krippendorff's Alpha) zwischen den Modellen und gegen ein manuelles Gegensample und exportiert einen sauberen, vollständig dokumentierten Datensatz.

Referenz-Anwendungsfall (erstes Realprojekt): BA-Arbeit Politikwissenschaft — Bundestagsreden der CDU 2020–2025, Codierung migrationspolitischer Redeabschnitte auf einer 4-stufigen Ordinalskala (0=Abgrenzung, 1=Eigenständig, 2=Partielle Akkommodation, 3=Weitgehende Akkommodation) plus Themenfeld (nominal: Migration/Asyl, Innere Sicherheit, Wohlfahrtsstaat), monatliche Aggregation, Merge mit DAWUM-Umfragedaten. Das Tool selbst ist aber **vollständig generisch**: Alles Projektspezifische liegt in Konfigurationsdateien, nichts davon im Code.

**Minimaler Anwendungsfall (muss ohne Umwege funktionieren):** Ein beliebiger Korpus (z. B. Tweets als CSV, Zeitungsartikel oder Briefe als Textdateien) wird importiert, von n Modellen codiert und auf Reliabilität geprüft — fertig. Zeitaggregation, externe Zeitreihen und Datumsangaben sind **optional** (`zeiteinheit: keine`; `date` darf NULL sein). Alle Zeitreihen-Features betreffen nur das Referenzprojekt und dürfen den generischen Pfad nicht komplizieren.

## 2. Leitprinzipien

1. **Reproduzierbarkeit**: Jede Codierung ist mit Modellversion, Prompt-Version, Parametern und Zeitstempel geloggt. Gleiche Config + gleiche Daten → nachvollziehbar gleicher Lauf.
2. **Nachprüfbarkeit**: Keine Codierung ohne wörtliche Belegstelle aus dem Text und kurze Begründung. Belegstellen werden programmatisch gegen den Originaltext validiert.
3. **Generischer Kern, projektspezifische Config**: Skala, Kategorien, Datenquelle, Modelle — alles in `config.yaml` / `codebuch.yaml`, nie hartcodiert.
4. **Robustheit**: Läufe sind idempotent und wiederaufnehmbar; jede API-Antwort wird sofort persistiert; Abbruch kostet nie Ergebnisse.
5. **Einfachheit**: Ein Befehl zum Starten, Onboarding per Web-UI, keine Cloud-Abhängigkeit außer den gewählten LLM-APIs.

## 3. Tech-Stack

- Python ≥ 3.11, alle Abhängigkeiten via pip, Versionen in `requirements.txt` gepinnt
- **Streamlit** — Web-UI (Onboarding, Dashboard, Blindcodierung, Ergebnisse)
- **LiteLLM** — einheitlicher Client für alle OpenAI-kompatiblen APIs (Uni-Hosts/vLLM/Open WebUI, OpenAI, Anthropic, DeepSeek, Qwen, Mistral) und Ollama
- **SQLite** — einzige Datenbank, eine Datei pro Projekt (`projekt.db`)
- **pandas**, **krippendorff** (PyPI-Paket), **pydantic** (Config-Validierung), **Jinja2** (HTML-Reports), **python-dotenv**, **pytest**
- Alle nutzerseitigen Texte (UI, CLI-Meldungen, Reports) laufen über einen leichtgewichtigen i18n-Katalog (`kodiak/i18n.py`, EN/DE, keine neue Abhängigkeit): **Englisch ist Default- und Referenzsprache**, Deutsch vollständig gepflegt; Umschaltung per `sprache: en|de` in der Config plus Auswahl in der UI. Code, Kommentare, Commits Englisch. YAML-Config-Schlüssel bleiben in v1 deutsch (API-Stabilität; die englische Doku erklärt sie)

## 4. Repository-Struktur

```
kodiak/
├── app.py                  # Streamlit-Einstieg (UI)
├── kodiak/
│   ├── cli.py              # CLI: import|segment|code|review|analyze (alles auch ohne UI nutzbar)
│   ├── config.py           # pydantic-Modelle für config.yaml + codebuch.yaml
│   ├── db.py               # SQLite-Schema + Zugriffsschicht
│   ├── importers/          # Plugin-Importer (siehe 8.1)
│   │   ├── base.py         #   Interface: load(params) -> list[Document]
│   │   ├── generic_csv.py
│   │   ├── txt_folder.py
│   │   ├── docx_folder.py
│   │   └── bundestag_opendata.py
│   ├── segmenter.py        # Segmentierungsstrategien
│   ├── prompts.py          # Prompt-Bau aus Codebuch, Versionierung (Hash)
│   ├── coding.py           # LLM-Aufrufe, Validierung, Retry, Parallelität, Resume
│   ├── reliability.py      # Alpha, Prozent-Übereinstimmung, Bootstrap-CI, Paarmatrix
│   ├── aggregate.py        # Zeitaggregation, Merge externer Zeitreihen
│   ├── reports.py          # HTML-Reports (Rede-Ansicht, Alpha-Bericht, Methodenbericht)
│   └── export.py           # CSV/Parquet-Exporte
├── templates/              # Jinja2-Templates für Reports
├── examples/
│   ├── beispiel_codebuch.yaml
│   ├── beispiel_config.yaml
│   └── beispiel_daten.csv  # 20 Mini-Texte zum Ausprobieren
├── tests/
├── requirements.txt
├── .env.example            # Vorlage für API-Keys
├── .gitignore              # schließt .env, projekte/ aus
└── README.md               # Installation, Schnellstart, Ordner-Erklärung
```

Beim ersten Start (UI oder `kodiak init <name>`) wird ein Projektordner angelegt:

```
projekte/<projektname>/
├── config.yaml
├── codebuch.yaml
├── daten/eingang/          # hier legt der Nutzer Rohdaten ab (bei Datei-Importern)
├── daten/extern/           # externe Zeitreihen-CSVs (z. B. Umfragedaten)
├── projekt.db
└── ergebnisse/             # alle Outputs (siehe 8.8)
```

## 5. Datenmodell (SQLite)

```
documents(id, source_id UNIQUE, title, date, meta_json, text, created_at)
segments(id, document_id FK, position, char_start, char_end, text,
         relevant BOOL NULL, relevance_source TEXT NULL, created_at)
coders(id, type CHECK IN ('llm','human'), name, provider, model,
       params_json, active BOOL)
prompt_versions(id, hash UNIQUE, template_text, codebook_yaml, created_at)
runs(id, coder_id FK, prompt_version_id FK, started_at, finished_at,
     status, stats_json)          -- stats: n_ok, n_invalid, tokens, kosten
codings(id, segment_id FK, coder_id FK, run_id FK, prompt_version_id FK,
        variable, value, quotes_json, rationale, raw_response,
        valid BOOL, error TEXT NULL, repeat_index INT DEFAULT 0, created_at,
        UNIQUE(segment_id, coder_id, variable, prompt_version_id, repeat_index))
notizen(id, segment_id FK, coder_id FK, typ CHECK IN ('unsicher','fund'),
        text, created_at)               -- ab M3 (additiv; Migrationsnotiz in docs/dev/ENTSCHEIDUNGEN.md)
```

Menschliche Codierungen sind `codings` mit `coder.type='human'` (raw_response leer). Der UNIQUE-Constraint macht Läufe idempotent: Schon codierte Kombinationen werden übersprungen → Resume gratis.

## 6. Konfigurationsdateien

### 6.1 `config.yaml` (Beispiel, von pydantic validiert)

```yaml
projekt:
  name: cdu-afd-rhetorik
  beschreibung: "..."
sprache: en                           # en | de — Sprache für UI, CLI-Meldungen und Reports
import:
  importer: bundestag_opendata        # oder generic_csv, txt_folder, docx_folder
  params:                             # importer-spezifisch
    wahlperioden: [19, 20, 21]
    fraktion: "CDU/CSU"
    von: 2020-01-01
    bis: 2025-12-31
segmentierung:
  strategie: absaetze                 # ganzer_text | absaetze | regex | zusammenhaengend
  min_zeichen: 200                    # kürzere Segmente mit Nachbarn mergen
relevanzfilter:                       # optional, zweistufig (siehe 8.3)
  aktiv: true
  methode: llm                        # schlagwoerter | llm | beides (Schlagwort-Vorfilter, LLM bestätigt)
  schlagwoerter: [migration, asyl, flüchtling, abschiebung, remigration, ...]
  modell: uni-llama-8b                # billiges Modell für ja/nein
modelle:                              # die Codierer
  - name: uni-llama-70b
    provider: openai_compatible
    base_url: https://ki.uni-marburg.de/api/v1
    modell_id: llama-3.3-70b
    key_env: UNI_API_KEY              # Key selbst nur in .env
    temperature: 0.0
    max_parallel: 4
  - name: deepseek-v3
    provider: openai_compatible
    base_url: https://api.deepseek.com/v1
    modell_id: deepseek-chat
    key_env: DEEPSEEK_KEY
    temperature: 0.0
  - name: mistral-lokal
    provider: ollama
    modell_id: mistral-small
codierung:
  wiederholungen: 1                   # k>1 → Intra-Coder-Konsistenz messbar
  dokument_kontext: true              # Segment + gekürzter Dokumentkontext in Prompt
  kostenlimit_eur: 30                 # Lauf stoppt bei Überschreitung (Schätzung)
stabilitaet:                          # optionales Modul (siehe 8.9) — kein Pflichtschritt
  paraphrasen: 5
  subsample_n: 30
pruefung:
  stichprobe_prozent: 12
  stichprobe_min_n: 250               # gezogen wird das Maximum aus Prozent- und Absolutvorgabe
  dissens_faelle_einschliessen: true
  blind: true
  gefiltert_prozent: 5                # nur bei aktivem Relevanzfilter: Zufallssample verworfener
  gefiltert_min_n: 30                 # Segmente für die False-Negative-Schätzung (siehe 8.3)
auswertung:
  zeiteinheit: monat                  # keine | woche | monat | quartal | jahr
  datumsfeld: date
  externe_reihen:
    - datei: daten/extern/dawum_afd.csv   # Spalten: datum, wert
      name: afd_umfrage
```

### 6.2 `codebuch.yaml`

```yaml
kontext: |
  Freitext: Untersuchungsgegenstand, theoretischer Rahmen, Referenzmaterial
  (z. B. extrahierte AfD-Frames). Wird dem Modell als Hintergrund gegeben.
variablen:
  - name: konvergenz
    typ: ordinal                      # nominal | ordinal
    beschreibung: "Grad der rhetorischen Annäherung an AfD-Positionen"
    kategorien:
      - wert: 0
        label: Abgrenzung
        farbe: "#1D9E75"
        definition: "Explizite Distanzierung von AfD-Positionen ..."
        abgrenzung: "Unterschied zu 1: aktive Distanzierung liegt vor"
        beispiele:
          positiv: ["<Ankerbeispiel-Zitat>"]
          negativ: ["<Beispiel, das NICHT 0 ist, mit Grund>"]
      - wert: 1
        label: Eigenständige Positionierung
        ...
  - name: themenfeld
    typ: nominal
    kategorien: [migration_asyl, innere_sicherheit, wohlfahrtsstaat]
```

Jede Variable wird pro Segment codiert. Ankerbeispiele und Abgrenzungsregeln sind Pflichtfelder im UI-Editor (Qualitätsstandard der Inhaltsanalyse) — technisch optional, aber das Onboarding warnt, wenn sie fehlen.

## 7. Onboarding (Streamlit-Wizard)

Sieben Schritte; jeder schreibt in `config.yaml`/`codebuch.yaml`/`.env`. Jederzeit abbrech- und wiederaufnehmbar. Alle Einstellungen später unter „Einstellungen" änderbar.

1. **Projekt**: Name, Beschreibung → legt Ordnerstruktur + DB an.
2. **Datenquelle**: Importer wählen (Dropdown mit Beschreibung), Parameter eingeben. Bei Datei-Importern: UI zeigt an, welche Dateien in `daten/eingang/` gehören, und listet gefundene Dateien live. Bei CSV: Spalten-Mapping (welche Spalte ist Text, ID, Datum, Metadaten). Button „Testimport (10 Dokumente)" mit Vorschau.
3. **Segmentierung & Filter**: Strategie wählen, Vorschau an einem Beispieldokument (zeigt die entstehenden Segmente). Relevanzfilter konfigurieren, Vorschau der Trefferquote auf Testimport.
4. **Codebuch**: Formular-Editor (Variablen, Typ, Kategorien mit Definition, Farbe, Ankerbeispielen) oder YAML-Upload. Live-Vorschau des generierten Prompts. Komfortfunktion „Mehrfachnennung": legt aus einer Kategorienliste automatisch je eine binäre Ja/Nein-Variable an (Mehrfach-Labels pro Segment bleiben so Alpha-tauglich).
5. **Modelle**: Pro API: Name, base_url, Modell-ID, Key (wird nur in `.env` geschrieben), Temperature. Button **„Verbindung testen"** (Mini-Completion) mit grünem/rotem Status. Beliebig viele Modelle, aktivierbar/deaktivierbar per Checkbox. Warnung bei < 3 aktiven Codierern (Alpha mit 2 Codierern möglich, aber schwächer interpretierbar).
6. **Reliabilität & Prüfung**: Stichprobenquote, Dissens-Fälle einschließen ja/nein, Blindmodus, Wiederholungsläufe k.
7. **Auswertung**: Zeiteinheit, Datumsfeld, externe Zeitreihen (CSV-Upload mit Spalten-Mapping), Exportformate. Abschluss: Zusammenfassung + geschätzte Kosten pro Modell (siehe 8.4) → „Projekt startklar".

## 8. Workflow im Detail

Dashboard zeigt die Schritte als Karten mit Status (offen/läuft/fertig, Kennzahlen). Alles auch per CLI: `kodiak import|segment|code|review|analyze --projekt <name>`.

### 8.1 Import

Importer-Interface: `load(params) -> Iterator[Document]` mit `Document = {source_id, title, date, text, meta: dict}`. `source_id` dedupliziert (Re-Import überspringt Vorhandenes).

- **generic_csv**: eine Zeile = ein Dokument, Spalten-Mapping aus Config.
- **txt_folder / docx_folder**: eine Datei = ein Dokument; Datum aus Dateiname-Pattern oder Metadaten-CSV daneben.
- **bundestag_opendata**: lädt Plenarprotokoll-XML vom Open-Data-Portal des Bundestags (ab WP 19 strukturiert: `<rede>`-Elemente mit Redner, Fraktion, Absätzen). Filter: Fraktion, Zeitraum, optional Rolle. Eine Rede = ein Dokument. Zwischenspeichert Roh-XML in `daten/eingang/` (kein Doppel-Download).

### 8.2 Segmentierung

Strategien: `ganzer_text` (1 Dokument = 1 Segment), `absaetze` (an Absatzgrenzen, kurze Segmente unter `min_zeichen` mit Folgeabsatz gemergt), `regex` (eigenes Trennmuster), `zusammenhaengend` (Absätze, dann Merge aufeinanderfolgender Absätze zum selben Thema per billigem LLM-Aufruf — optional, v2). `char_start/char_end` werden gespeichert, damit Reports Segmente im Originaltext verorten können.

### 8.3 Relevanzfilter (optional, zweistufig)

Bei großen Korpora wird nicht jedes Segment codiert: Stufe 1 Schlagwort-Vorfilter (billig, hoher Recall), Stufe 2 billiges LLM bestätigt Relevanz (ja/nein + Beleg). Ergebnis in `segments.relevant` + Herkunft. Nicht-relevante Segmente bleiben in der DB (Salienz-Messung: Anteil relevanter Segmente pro Zeiteinheit ist selbst eine Kennzahl — im Referenzprojekt die Salienz-Dimension).

**Filter-Validierung (Pflicht bei aktivem Filter):** Die Prüfliste enthält zusätzlich ein Zufallssample verworfener Segmente (`stratum=gefiltert`; Default 5 % der Verworfenen, min. 30); menschliche Codierer beurteilen deren Relevanz blind. Daraus schätzt `analyze` die False-Negative-Quote des Filters und weist sie im Reliabilitäts- und Methodenbericht aus. Ohne diese Schätzung wäre der Filter ein unkontrollierter blinder Fleck: eine KI entschiede unbeobachtet, welche Stellen nie codiert werden.

### 8.4 Codierung

- **Prompt-Bau**: System-Prompt = Rolle („Du bist ein Codierer in einer wissenschaftlichen Inhaltsanalyse…") + `kontext` + vollständiges Codebuch (Definitionen, Abgrenzungsregeln, Ankerbeispiele). User-Prompt = Segment (+ optional gekürzter Dokumentkontext: Titel, Datum, umgebende Sätze). Erzwungene JSON-Antwort:
  ```json
  {"codierungen": [{"variable": "konvergenz", "wert": 2,
     "belege": ["wörtliches Zitat aus dem Segment"],
     "begruendung": "max. 2 Sätze"}]}
  ```
- **Prompt-Versionierung**: Hash über Template + Codebuch. Jede Codebuch-Änderung erzeugt neue `prompt_version`; alte Codierungen bleiben erhalten und sind als veraltet erkennbar. Auswertung nutzt standardmäßig nur die neueste Version.
- **Validierung jeder Antwort**: (a) JSON parsebar und schema-konform (pydantic), (b) Wert in erlaubten Kategorien, (c) **Beleg-Check**: jedes Zitat muss nach Whitespace-/Anführungszeichen-Normalisierung wörtlich im Segment vorkommen. Fehlschlag → 1 Retry mit Fehlerhinweis im Prompt → bei erneutem Fehlschlag `valid=false` + Grund; ungültige Codierungen fließen nie in die Auswertung, tauchen aber im Bericht auf (Quote pro Modell = Qualitätsindikator).
- **Ausführung**: Thread-Pool pro API mit `max_parallel`; Retry mit exponentiellem Backoff bei 429/5xx (max. 5 Versuche); jedes Ergebnis sofort committed; Fortschrittsbalken pro Modell in UI und CLI. Resume über UNIQUE-Constraint.
- **Kostenschätzung vor dem Lauf**: Tokens ≈ Zeichen/4 für Prompt+Codebuch+Segment, × Segmentzahl × Modelle × k; Preise pro Modell optional in Config. Anzeige vor Start, Abbruch bei `kostenlimit_eur`.
- **Temperature 0** als Default; Hinweis in Doku, dass LLMs trotzdem nicht perfekt deterministisch sind — deshalb ist k>1 (Wiederholungen) als Intra-Coder-Reliabilitätsmessung vorgesehen.
- **Reproduzierbarkeits-Logging**: `seed` wird gesetzt und in `coders.params_json` persistiert, wo der Provider es unterstützt; bei Ollama zusätzlich Modell-Digest und Quantisierung (beim Lauf-Start abgefragt). Doku empfiehlt für publikationskritische Läufe offene, lokal versionierte Modelle sowie ein mitvalidiertes Open-Weight-Backup-Modell (API-Modelle können still verändert oder abgeschaltet werden).

### 8.5 Pilotmodus (Pflicht-Empfehlung im UI-Flow)

Vor der Vollcodierung: Zufallssample (Default 30 Segmente) → alle Modelle codieren → UI zeigt Alpha, Konfusionsmatrix und alle Dissens-Fälle nebeneinander (Segment, Labels, Begründungen). Nutzer verbessert Codebuch (typisch: Abgrenzungsregeln schärfen) → neue Prompt-Version → Pilot wiederholen. Erst danach Button „Vollcodierung starten". Das UI erzwingt den Pilot nicht hart, rät aber deutlich dazu (Standard guter Inhaltsanalyse: Codebuch-Erprobung vor Feldphase). Optionale Pilot-Diagnostik **Reihenfolge-Test** (UI-Schalter / CLI-Flag `--reihenfolge-test`): codiert das Pilotsample zusätzlich mit zufällig permutierter Kategorien-Reihenfolge im Prompt und zeigt Verteilungsverschiebungen (Positions-Bias-Check). Gilt nur für nominale Variablen (bei Ordinalskalen ist die Reihenfolge inhaltlich bedeutsam und bleibt fix); rein diagnostisch, fließt nie in Auswertungen ein.

### 8.6 Manuelle Prüfung (Blindcodierung)

Stichprobe: geschichtete Zufallsauswahl über den Zeitraum; Umfang = Maximum aus `stichprobe_prozent` und `stichprobe_min_n` (Warnung bei voraussichtlich <20 Fällen pro Kategorie und bei <2 menschlichen Codierern). Optional plus alle Dissens-Fälle (`stratum=dissens`, getrennt ausgewiesen, da nicht zufällig!); bei aktivem Relevanzfilter zusätzlich `stratum=gefiltert` (siehe 8.3). Mehrere menschliche Codierer möglich (Name wählbar).

**Blindcodierungs-UI (M3, verbindliches Design):** Geführter Karten-Flow, ein Prüfsegment pro Ansicht: Segmenttext groß; Dokumentkontext (Titel, Datum, umgebender Text) einklappbar darüber; pro Variable die Kategorien als Buttons mit Label und Kurzdefinition (Hover); Codebuch (Definitionen, Abgrenzungsregeln, Ankerbeispiele) permanent in einer Seitenleiste. Ein Klick pro Variable; sind alle Variablen codiert, automatischer Sprung zum nächsten Segment; Tastatur-Shortcuts (Kategorienwerte); Fortschrittsanzeige; Pause/Resume (Stand persistiert). Codierer-Auswahl beim Start, Segmentreihenfolge randomisiert, keinerlei Modell-Labels oder -Hinweise sichtbar. Pro Segment optional: Kommentar (→ `codings.rationale` des Human-Coders), „Unsicher"-Flag und „Fund melden" (relevante Stelle im umgebenden Kontext, die nicht im Sample ist oder vom Relevanzfilter verworfen wurde) → additive Tabelle `notizen(id, segment_id, coder_id, typ CHECK IN ('unsicher','fund'), text, created_at)` (Migrationsnotiz in `docs/dev/ENTSCHEIDUNGEN.md`; codings-Schema unangetastet). Trennung Blind vs. Review: Report-/Dissens-Ansichten (8.8) sind separate Seiten; die App warnt beim Wechsel Report → Blindcodierung; die Regel „wer Modell-Labels eines Segments gesehen hat, codiert es nicht mehr blind" steht verbindlich in `docs/methode.md` (technisch über Sitzungen hinweg nicht erzwingbar). Export/Import der Prüfliste als CSV bleibt vollwertiger Parallelweg für Offline-Codierung.

### 8.7 Auswertung

- **Reliabilität**: Krippendorff's Alpha (Messniveau aus Variablentyp: nominal/ordinal), gesamt und paarweise Coder-Matrix; Bootstrap-Konfidenzintervall (n=1000); Prozent-Übereinstimmung als Zweitmaß; bei k>1 Intra-Coder-Alpha pro Modell. **Primäre berichtbare Kennzahl ist Mensch×LLM auf der Zufallsstichprobe** (gesamt und je Modell); LLM×LLM wird als „Konsistenz zwischen Modellen" ausgewiesen, nie als Validitätsnachweis (korrelierte Fehler, siehe `docs/BELASTBARKEITS_REVIEW.md` §3); `analyze` warnt, wenn keine Human-Codings vorliegen. Zusätzlich je Modell gegen die Human-Codings: Konfusionsmatrix + Precision/Recall/F1 pro Kategorie. Getrennte Berechnung: nur Zufallsstichprobe (berichtbarer Wert) vs. inkl. Dissens-Fälle (nur diagnostisch).
- **Konsenslabel**: pro Segment Modalwert (nominal) bzw. Median (ordinal) über die Modelle; Segmente ohne Mehrheit werden geflaggt. Konsens ist eine Zusatzspalte, ersetzt nie die Einzel-Codierungen.
- **Aggregation** (nur bei `zeiteinheit != keine`): pro Zeiteinheit Mittelwert/Anteile je Variable + Salienz (Anteil relevanter Segmente) + Merge externer Zeitreihen auf die Zeiteinheit. Ohne Zeiteinheit entfallen `zeitreihe.csv` und der Merge ersatzlos; alle übrigen Outputs sind davon unabhängig.

### 8.8 Outputs (`ergebnisse/`)

```
datensatz.csv        # long: segment × coder × variable, mit Belegen, Begründung, valid
datensatz_wide.csv   # 1 Zeile pro Segment, Spalten je Coder/Variable + Konsens
zeitreihe.csv        # Zeiteinheit × Kennzahlen × externe Reihen
reliabilitaet.html   # Alpha (+CI), Paarmatrix, Konfusionsmatrizen, Invalid-Quoten
reports/<dokument>.html  # Volltext, Segmente farbig nach Label (Farbe aus Codebuch),
                         # Umschalter zwischen Codierern, Belege hervorgehoben, Begründungen
methodenbericht.md   # auto-generiert, siehe 9
log/                 # Rohantworten (JSONL pro Lauf), Config- und Codebuch-Snapshots
```

Alle CSVs UTF-8, Dezimalpunkt, ISO-Datum; zusätzlich Parquet.

### 8.9 Prompt-Stabilitätsmodul (optional)

`kodiak stability --projekt <name>`: erzeugt `stabilitaet.paraphrasen` Paraphrasen des System-Prompt-Gerüsts (Rollen- und Instruktionstext; **Codebuch-Definitionen, Kategorien, Abgrenzungsregeln und Ankerbeispiele bleiben wörtlich unverändert**), codiert ein Zufalls-Subsample von `stabilitaet.subsample_n` Segmenten mit jeder Paraphrase je aktivem Modell und berechnet Alpha über die Paraphrasen (Inter-Prompt-Reliabilität, vgl. Barrie/Palaiologou/Törnberg 2024). Die Paraphrasen erzeugt einmalig das erste aktive Modell; sie werden gespeichert und sind vor dem Lauf editierbar. Jede Paraphrase wird als eigene `prompt_version` persistiert — ihr Hash entspricht nie dem des aktiven Codebuch+Templates, daher bleiben diese Codierungen von `analyze`/Export automatisch ausgeschlossen. Ergebnis: eigener Abschnitt „Prompt-Stabilität" im Reliabilitätsbericht (diagnostisch). Strikt optional — kein Schritt des Standard-Workflows; die UI bietet das Modul unter „Erweitert" an.

## 9. Wissenschaftliche Standards

- **Methodenbericht** (auto-generiert, MD): Datenquelle + Abrufdatum, n Dokumente/Segmente, Filterkriterien, -quoten und False-Negative-Schätzung (8.3), alle Modelle mit exaktem Modellversions-String, Provider, Zugriffsart, Parametern, Seeds und (Ollama) Digest/Quantisierung, Lauf-Zeiträume, **alle** Prompt-Versionen inkl. Pilot-Iterationen (Hashes, Zeitstempel, ggf. Pilot-Alpha — dokumentiert den Suchprozess gegen den Verdacht selektiven Berichtens), k, Stichprobendesign inkl. `stichprobe_min_n` und Ziehungswahrscheinlichkeiten (anschlussfähig an DSL-Biaskorrektur), alle Alpha-Werte mit CI und n (Mensch×LLM als primäre Kennzahl, LLM×LLM als Konsistenz), Konfusionsmatrizen + Precision/Recall/F1 pro Kategorie je Modell, Invalid-/Beleg-Fehlerquoten pro Modell, Datenschutz-Absatz (welche Daten an welchen Anbieter übermittelt wurden), Limitationen-Textbaustein (Nicht-Determinismus bei API-Modellen, korrelierte Fehler zwischen LLMs, Trainingsdaten-Kontamination, Downstream-Bias mit DSL-Verweis, Modell-Deprecation). Direkt als Methodenkapitel-Grundlage/Anhang nutzbar. Der Bericht wird in der eingestellten Sprache erzeugt (`sprache`) — für die BA also deutsch, für Publikationen englisch.
- **Vollarchivierung**: Rohantworten, Config- und Codebuch-Snapshots pro Lauf in `log/` — jede Zahl im Datensatz ist bis zur API-Antwort rückverfolgbar.
- **Trennung berichtbar/diagnostisch**: Reliabilitätswerte aus Zufallsstichproben klar getrennt von Dissens-Analysen.
- **Kein Überverkauf**: Keine Konfidenz-Selbsteinschätzung der Modelle im Default (schlecht kalibriert); Konsenslabel als abgeleitete Größe gekennzeichnet. LLM×LLM-Übereinstimmung wird nirgends als Validitäts- oder Reliabilitätsnachweis formuliert (immer „Konsistenz zwischen Modellen").

## 10. Fehlerbehandlung & Edge Cases

API nicht erreichbar → Lauf pausiert nach max. Retries, Status im Dashboard, Resume-Button. Ollama nicht gestartet → klare Fehlermeldung mit Startbefehl. Ungültiges JSON/halluzinierter Beleg → siehe 8.4. Segment länger als Kontextfenster → Warnung beim Segmentieren, Vorschlag kleinerer Einheit. Doppelter Import → dedupliziert via `source_id`. Kostenlimit erreicht → sauberer Stopp, Teilergebnisse bleiben gültig. `.env` fehlt → Onboarding-Hinweis statt Crash. Windows/macOS/Linux: nur pfad-agnostische Stdlib-Pfade (`pathlib`).

## 11. Tests

- Unit: Alpha-Berechnung gegen publizierte Referenzwerte (Krippendorff-Lehrbuchbeispiele); Beleg-Normalisierung; Importer gegen Fixture-Dateien (inkl. echtem Bundestags-XML-Ausschnitt); Config-Validierung (fehlerhafte YAMLs → verständliche Meldungen). Ab M3/M4 zusätzlich: Konfusionsmatrix/Precision/Recall/F1 gegen handgerechnete Referenzfälle; Stichprobenziehung mit `stichprobe_min_n`- und `gefiltert`-Logik; `notizen`-Tabelle; False-Negative-Schätzung; Stabilitätsmodul mit Mock-LLM.
- Integration: Mock-LLM (deterministische Fake-Antworten) → kompletter Durchlauf Import→Export auf `examples/`-Daten; prüft DB-Zustand, Resume-Verhalten, Report-Generierung.
- `examples/` dient zugleich als manueller Smoke-Test und README-Tutorial („in 10 Minuten zum ersten Alpha").

## 12. Dokumentation (GitHub-Seite)

Die README ist ein eigenes Deliverable mit Anspruch: **auch technisch wenig versierte Nutzer müssen dem gesamten Prozess folgen können.** Anforderungen:

- **Aufbau**: Kurzbeschreibung mit Workflow-Grafik (SVG, eingecheckt unter `docs/assets/`) ganz oben → „Was du brauchst" (Checkliste: Python, mind. eine API oder Ollama) → Installation in nummerierten Einzelschritten mit exakten Befehlen zum Kopieren, getrennt für Windows/macOS → Schritt-für-Schritt-Anleitung entlang des Onboardings, **jeder Schritt mit Screenshot** der UI → „In 10 Minuten zum ersten Ergebnis"-Tutorial mit dem `examples/`-Projekt.
- **Sprache**: README und Doku bilingual — englische Hauptfassung (internationale Adoption, Journal-Review), deutsche Vollfassung verlinkt; kein unerklärter Jargon; Fachbegriffe (Codebuch, Segment, Krippendorff's Alpha, API-Key, Prompt) in einem kurzen Glossar erklärt.
- **Grafiken**: Workflow-Diagramm (Datenquelle → Import → Codierung durch n Modelle → Prüfung → Auswertung → Outputs), Screenshot je Onboarding-Schritt, Beispiel eines fertigen HTML-Reports, Beispiel des Reliabilitätsberichts.
- **FAQ & Troubleshooting**: häufige Fehler mit Lösung (Verbindungstest rot, Ollama nicht gestartet, `.env` fehlt, Kostenfragen, „Welche Datei gehört in welchen Ordner?").
- **Wissenschaftlicher Teil** (separate Seite `docs/methode.md`): was das Tool methodisch tut und was nicht, wie Alpha zu interpretieren ist, Zitiervorschlag, Limitationen.
- Screenshots werden nach Fertigstellung der UI erstellt (M5); bis dahin Platzhalter mit TODO-Liste.

## 13. Implementierungsreihenfolge

1. **M1 — Kern ohne UI**: db, config, generic_csv-Importer, Segmentierung (ganzer_text/absaetze), Prompt-Bau, Codierung mit Validierung/Resume, Alpha, CSV-Export, CLI. *Danach ist das Tool bereits wissenschaftlich nutzbar.*
2. **M2 — UI**: i18n-Infrastruktur (`kodiak/i18n.py`, Katalog EN/DE, `sprache`-Config + UI-Umschalter, Migration der deutschen M1-CLI-/Fehlertexte in den Katalog; dabei auch die M1-Tests umstellen, die deutsche Meldungstexte asserten — künftig gegen Katalog-Keys bzw. EN-Referenztexte testen), Onboarding-Wizard, Dashboard, Lauf-Fortschritt, Verbindungstests.
3. **M3 — Prüfung & Reports**: Blindcodierungs-UI (Karten-Flow, 8.6) inkl. `notizen`-Tabelle, HTML-Dokumentreports, Reliabilitätsbericht inkl. Konfusionsmatrix + Precision/Recall/F1 pro Kategorie (8.7), `stichprobe_min_n` + Warnungen, Pilotmodus inkl. optionalem Reihenfolge-Test (8.5).
4. **M4 — Referenzprojekt**: bundestag_opendata-Importer, Relevanzfilter inkl. Pflicht-Validierung (8.3), Zeitaggregation + externe Reihen, erweiterter Methodenbericht (9), Reproduzierbarkeits-Logging (Seed, Ollama-Digest; 8.4).
5. **M5 — Härtung & Doku**: Tests, Kostenschätzung, docx/txt-Importer, Prompt-Stabilitätsmodul (8.9), README mit Screenshots und Grafiken (Abschnitt 12, bilingual DE/EN), Beispielprojekt, Publikationsvorbereitung nach `docs/PUBLIKATIONSPLAN.md` (pyproject/PyPI, CITATION.cff, Zenodo-DOI, CI), Lizenz (MIT).

Geschätzter Umfang: M1 ~2–3 Tage, M2–M3 ~3–4 Tage, M4–M5 ~2–3 Tage (KI-gestützte Entwicklung).

## 14. Nicht-Ziele (v1)

Kein Multi-User/Server-Betrieb, keine Cloud-Speicherung, kein Fine-Tuning, keine automatische Codebuch-Generierung, kein PDF-Import (v2), keine LLM-Segmentierung (v2), keine Statistik über deskriptive Kennzahlen hinaus (Regressionen etc. macht der Nutzer in R/Python auf Basis der Exporte). Kein freies Span-Codieren durch Codierer (Unitizing-Problem; Einheiten sind deterministisch segmentiert — bewusste Designentscheidung, siehe `docs/dev/ENTSCHEIDUNGEN.md`, 2026-07-05).

## 15. Akzeptanzkriterien

1. `pip install -r requirements.txt && streamlit run app.py` startet auf frischem System; Onboarding bis „startklar" ohne Handbuch möglich.
2. Beispielprojekt (`examples/`) läuft mit Mock-LLM komplett durch und erzeugt alle Outputs aus 8.8.
3. Ein Lauf lässt sich hart abbrechen (Prozess killen) und ohne Datenverlust fortsetzen; kein Segment wird doppelt codiert.
4. Jedes Zitat in `datensatz.csv` kommt wörtlich im zugehörigen Segment vor oder die Zeile ist `valid=false`.
5. Alpha-Werte stimmen mit Referenzimplementierung überein (Testfälle).
6. Codebuch-Änderung nach Teilcodierung zerstört keine Daten und ist in der Auswertung korrekt getrennt.
7. Neues Projekt mit anderem Codebuch + CSV-Daten ist ohne Codeänderung durchführbar.
8. Ein Projekt ohne Datumsangaben und ohne Zeitaggregation (reiner Codier- und Reliabilitätslauf, z. B. Tweets) läuft vollständig durch; keine Zeitreihen-Einstellung ist dafür erforderlich.
9. Eine technisch unerfahrene Testperson kann allein mit der README von der Installation bis zum ersten Ergebnis auf den Beispieldaten kommen.
10. `analyze` weist Mensch×LLM als primäre berichtbare Kennzahl aus, bezeichnet LLM×LLM als „Konsistenz zwischen Modellen" und warnt, wenn keine Human-Codings vorliegen.
11. Der Reliabilitätsbericht enthält je Modell Konfusionsmatrix und Precision/Recall/F1 pro Kategorie gegen die Human-Codings der Zufallsstichprobe (sobald Human-Codings existieren).
12. Bei aktivem Relevanzfilter erzeugt der Workflow eine False-Negative-Schätzung aus `stratum=gefiltert`; liegt keine vor, weisen Reliabilitäts- und Methodenbericht ausdrücklich darauf hin.
13. Sprachumschaltung: mit `sprache: en` sind sämtliche UI-, CLI- und Report-Texte englisch, mit `sprache: de` deutsch; fehlende Katalog-Einträge fallen sichtbar auf Englisch zurück (kein Crash).
