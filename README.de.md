# kodiak

*English version → [README.md](README.md)*

[![CI](https://github.com/nexusprojekts/kodiak/actions/workflows/ci.yml/badge.svg)](https://github.com/nexusprojekts/kodiak/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python ≥3.11](https://img.shields.io/badge/python-%E2%89%A53.11-blue.svg)](https://www.python.org/downloads/)
<!-- DOI-Badge — nach dem ersten Zenodo-Release aktivieren:
[![DOI](https://zenodo.org/badge/DOI/PLACEHOLDER.svg)](https://doi.org/PLACEHOLDER)
-->

**KI-gestützte Inhaltsanalyse mit Reliabilitätsprüfung** — codiere große Textmengen mit mehreren KI-Modellen gleichzeitig und miss, wie gut sie übereinstimmen.

![Workflow: Deine Texte → Import → Codierung durch mehrere KI-Modelle → Prüfung → Ergebnis](docs/assets/workflow.svg)

*Der Ablauf auf einen Blick: **Deine Texte** (CSV, Word, Textdateien oder Bundestagsreden) → **Import** (einlesen, in Abschnitte zerlegen, optional filtern) → **Codierung** (mehrere KI-Modelle bewerten jeden Abschnitt, jeweils mit wörtlichem Beleg und kurzer Begründung) → **Prüfung** (du codierst eine Zufallsstichprobe selbst, blind) → **Ergebnis** (Übereinstimmungswert α, farbige Reports, sauberer Datensatz).*

kodiak läuft komplett auf deinem Rechner, ist kostenlos und Open Source. Du brauchst keine Programmierkenntnisse: Eine Weboberfläche führt dich durch alle Schritte. Für Automatisierung gibt es zusätzlich eine Kommandozeile.

---

## Inhalt

- [Was macht kodiak?](#was-macht-kodiak)
- [Was du brauchst](#was-du-brauchst)
- [Installation](#installation)
- [Schritt für Schritt (der 7-Schritte-Assistent)](#schritt-für-schritt-der-7-schritte-assistent)
- [In 10 Minuten zum ersten Ergebnis](#in-10-minuten-zum-ersten-ergebnis)
- [Glossar](#glossar)
- [FAQ & Problemlösung](#faq--problemlösung)
- [Wissenschaftliche Methodik](#wissenschaftliche-methodik)
- [Zitieren](#zitieren)
- [Mitwirken](#mitwirken)
- [Lizenz](#lizenz)

---

## Was macht kodiak?

1. **Importieren** — deine Texte (CSV, Word `.docx`, Textdateien oder direkt Bundestagsreden aus dem Open-Data-Portal) werden eingelesen und in Analyseabschnitte („Segmente") zerlegt.
2. **Codieren** — mehrere KI-Modelle deiner Wahl (Uni-Server, DeepSeek, OpenAI, lokales [Ollama](https://ollama.com) …) bewerten jeden Abschnitt nach deinem Codebuch — jede Bewertung mit einer **wörtlichen Belegstelle** aus dem Text und einer kurzen Begründung. Jede Bewertung wird automatisch geprüft; steht das Zitat nicht wörtlich im Text, wird die Bewertung als ungültig markiert und fließt nie in die Auswertung ein.
3. **Prüfen** — du codierst eine Zufallsstichprobe selbst, **blind** (ohne zu sehen, wie die Modelle entschieden haben). Das Tool vergleicht alle Coder.
4. **Auswerten** — Krippendorff's Alpha (ein Übereinstimmungsmaß), Konfusionsmatrix und Precision/Recall/F1 pro Kategorie, farbige Volltext-Reports, ein automatisch erzeugter Methodenbericht und ein sauberer Datensatz (CSV **und** Parquet) für R, SPSS, Stata oder Python.

Alles darüber hinaus ist optional: eine Zeitachse (Aggregation nach Woche/Monat/… plus eigene externe Zeitreihen), ein zweistufiger Relevanzfilter für sehr große Korpora (mit einer verpflichtenden menschlichen Kontrolle der aussortierten Segmente), ein Pilotmodus, eine Kostenschätzung vor jedem Lauf und eine diagnostische Prompt-Stabilitätsprüfung.

---

## Was du brauchst

- [ ] Einen Computer mit **Windows, macOS oder Linux**
- [ ] **Python 3.11 oder neuer** — [Download](https://www.python.org/downloads/) (unter Windows im Installer *„Add Python to PATH"* anhaken)
- [ ] **Git** zum Herunterladen des Projekts — [Download](https://git-scm.com/downloads) (oder auf GitHub den grünen Knopf *Code → Download ZIP* nutzen)
- [ ] Zugang zu **mindestens einer KI**, entweder
  - einen **API-Schlüssel** (z. B. die KI eurer Uni oder ein Anbieter wie DeepSeek/OpenAI), **oder**
  - **[Ollama](https://ollama.com)** lokal installiert für **kostenlose** Modelle, die auf deinem eigenen Rechner laufen und keine Daten nach außen senden.

Du kannst mit einem einzigen Modell starten. Reliabilitätswerte brauchen mindestens zwei Coder (zwei Modelle, oder ein Modell plus deine eigene Prüfstichprobe) — siehe [In 10 Minuten zum ersten Ergebnis](#in-10-minuten-zum-ersten-ergebnis).

---

## Installation

kodiak wird aus dem Quellcode installiert. Kopiere den Block für dein Betriebssystem in ein Terminal und führe ihn Zeile für Zeile aus. (Ein PyPI-Paket unter dem Namen `kodiak-qda` ist für ein späteres Release geplant.)

### Windows (PowerShell)

```powershell
git clone https://github.com/nexusprojekts/kodiak.git
cd kodiak
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

> Blockiert PowerShell das Aktivierungsskript, führe einmalig im selben Fenster
> `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` aus und wiederhole dann die Aktivierungszeile.

### macOS / Linux (Terminal)

```bash
git clone https://github.com/nexusprojekts/kodiak.git
cd kodiak
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Es öffnet sich automatisch ein Browserfenster — der Einrichtungsassistent führt dich durch alles Weitere. Zum Beenden `Strg+C` im Terminal drücken. Beim nächsten Mal öffnest du ein Terminal im Ordner `kodiak`, aktivierst die Umgebung erneut (`.\.venv\Scripts\Activate.ps1` unter Windows, `source .venv/bin/activate` unter macOS/Linux) und startest wieder `streamlit run app.py`.

**Deine API-Schlüssel** kommen in eine Datei namens `.env` im Projektordner (nie auf GitHub — sie steht in `.gitignore`). Kopiere die Vorlage `.env.example` zu `.env` und trage deine Schlüssel ein; die Variablennamen müssen zu den `key_env`-Einträgen in deiner `config.yaml` passen. Der Assistent schreibt diese Datei in Schritt 5 für dich, wenn du einen Schlüssel eingibst.

---

## Schritt für Schritt (der 7-Schritte-Assistent)

Beim Start der App legst du zuerst ein Projekt an (Name und optional eine Beschreibung); kodiak erstellt Ordnerstruktur und Datenbank für dich. Danach führt dich ein Assistent durch sieben Schritte. Du kannst jederzeit abbrechen und wieder aufnehmen und alle Einstellungen später unter *Einstellungen* ändern.

### Schritt 1 — Projekt

Gib dem Projekt einen Namen und (optional) eine kurze Beschreibung. kodiak legt die Ordner an (`daten/eingang/` für deine Eingabedateien, `ergebnisse/` für die Outputs) sowie die Projektdatenbank.

![Assistent Schritt 1: Projekt anlegen](docs/assets/screenshots/wizard_1.png)

### Schritt 2 — Datenquelle

Wähle im Dropdown einen *Importer* und gib seine Parameter ein:

- **generic_csv** — eine Zeile = ein Dokument; du legst fest, welche Spalte Text, ID, Datum und Metadaten ist.
- **txt_folder** / **docx_folder** — eine Datei = ein Dokument aus einem Ordner; das Datum kann aus dem Dateinamen (per Muster) oder aus einer Metadaten-CSV daneben kommen.
- **bundestag_opendata** — lädt Plenarprotokoll-XML aus dem Open-Data-Portal des Bundestags (eine Rede = ein Dokument).

Bei Datei-Importern zeigt die Oberfläche an, welche Dateien in `daten/eingang/` gehören, und listet die gefundenen live auf. Ein Knopf *Testimport (10 Dokumente)* zeigt eine Vorschau, damit du das Mapping vor dem vollständigen Import prüfen kannst.

![Assistent Schritt 2: Datenquelle wählen](docs/assets/screenshots/wizard_2.png)

### Schritt 3 — Segmentierung & Filter

Lege fest, wie Dokumente in Segmente zerlegt werden (ganzer Text, nach Absätzen oder eigenes Muster), und sieh dir das Ergebnis an einem Beispieldokument an. Bei sehr großen Korpora kannst du den optionalen zweistufigen **Relevanzfilter** einschalten und die Trefferquote vorab prüfen. (Nutzt du den Filter, wird eine menschliche Kontrolle einer Stichprobe der verworfenen Segmente verpflichtend — siehe [Methodik-Seite](docs/methode.de.md).)

![Assistent Schritt 3: Segmentierung und optionaler Relevanzfilter](docs/assets/screenshots/wizard_3.png)

### Schritt 4 — Codebuch

Baue dein **Codebuch** — die Bewertungsanleitung, der die KI folgt. Pro Variable legst du den Typ fest (nominal oder ordinal) sowie die Kategorien mit je Definition, Farbe und Ankerbeispielen. Du kannst den Formular-Editor nutzen oder eine YAML-Datei hochladen; eine **Live-Vorschau** zeigt den exakten Prompt, der an die Modelle geht.

![Assistent Schritt 4: der Codebuch-Editor](docs/assets/screenshots/wizard_4.png)

### Schritt 5 — Modelle

Füge ein oder mehrere KI-Modelle hinzu. Pro Modell gibst du einen Namen, die API-Adresse (`base_url`), die Modell-ID, einen API-Schlüssel (wird nur in `.env` geschrieben) und die Temperature (Standard 0) ein. Der Knopf **Verbindung testen** schickt eine winzige Anfrage und zeigt grünen oder roten Status. Jedes Modell lässt sich per Checkbox aktivieren oder deaktivieren. kodiak warnt bei weniger als drei aktiven Codern (Alpha ist mit zwei möglich, aber schwerer interpretierbar).

![Assistent Schritt 5: KI-Modelle verbinden](docs/assets/screenshots/wizard_5.png)

### Schritt 6 — Reliabilität & Prüfung

Lege fest, wie deine menschliche Prüfstichprobe gezogen wird: Umfang (Prozentsatz und absolutes Minimum), ob die Dissens-Fälle hinzukommen, Blindmodus und die Zahl der Wiederholungsläufe `k` pro Modell (ein Maß dafür, wie konsistent ein einzelnes Modell mit sich selbst ist).

![Assistent Schritt 6: Einstellungen zu Reliabilität und Prüfung](docs/assets/screenshots/wizard_6.png)

### Schritt 7 — Auswertung

Optional fügst du eine Zeitachse hinzu (Aggregation nach Woche/Monat/Quartal/Jahr, Datumsfeld wählen, eigene externe Zeitreihen zum Zusammenführen hochladen) und wählst die Exportformate. Eine Zusammenfassung zeigt die geschätzten Kosten pro Modell. Mit *Projekt startklar* schließt du ab.

![Assistent Schritt 7: Auswertung und Kostenübersicht](docs/assets/screenshots/wizard_7.png)

### Nach dem Assistenten

Ab hier arbeitest du auf dem **Dashboard**, das jeden Arbeitsschritt als Karte mit Status zeigt. Du lässt zuerst einen **Pilot** auf einer kleinen Stichprobe laufen, dann die Vollcodierung, dann die **Blindprüfung**, und schließlich öffnest du die **Ergebnisse**.

| Dashboard | Pilot | Blindprüfung | Ergebnisse |
|---|---|---|---|
| ![Dashboard](docs/assets/screenshots/dashboard.png) | ![Pilot](docs/assets/screenshots/pilot.png) | ![Blindprüfung](docs/assets/screenshots/review.png) | ![Ergebnisse](docs/assets/screenshots/results.png) |

Die erzeugten Reports sind einfache HTML-Dateien, die sich in jedem Browser öffnen lassen: ein farbiger Dokumentreport und ein Reliabilitätsbericht.

| Dokumentreport | Reliabilitätsbericht |
|---|---|
| ![Dokumentreport](docs/assets/screenshots/report_document.png) | ![Reliabilitätsbericht](docs/assets/screenshots/report_reliability.png) |

Eine *Erweitert*-Seite bietet das optionale, diagnostische **Prompt-Stabilitätsmodul**.

---

## In 10 Minuten zum ersten Ergebnis

kodiak bringt im Ordner `examples/` ein Mini-Beispielprojekt mit — 20 kurze, fiktive Forenbeiträge zum Thema Homeoffice und ein fertiges Codebuch. Du kannst den kompletten Ablauf **offline** mit einem *Mock*-Modell durchspielen (ein deterministischer Platzhalter, der keinen API-Schlüssel braucht und nichts kostet).

Öffne ein Terminal im Ordner `kodiak`, aktiviere die Umgebung (siehe [Installation](#installation)) und führe diese Befehle nacheinander aus:

```bash
# 1. Projekt anlegen — kopiert zugleich die Beispiel-Config und das Codebuch hinein
python -m kodiak.cli init demo

# 2. Die 20 Beispieltexte einlesen
python -m kodiak.cli import --projekt demo

# 3. In Segmente zerlegen (hier: ein Segment pro Text)
python -m kodiak.cli segment --projekt demo

# 4. Mit dem Offline-Mock-Modell codieren (kein Schlüssel, keine Kosten)
python -m kodiak.cli code --projekt demo --mock

# 5. Ergebnisse berechnen und alle Outputs schreiben
python -m kodiak.cli analyze --projekt demo
```

`init demo` legt das Projekt unter `projekte/demo/` an. Nach Schritt 5 findest du in `projekte/demo/ergebnisse/`:

- `datensatz.csv` / `datensatz.parquet` — der Long-Datensatz (eine Zeile pro Segment × Coder × Variable, mit Belegen und Begründungen)
- `datensatz_wide.csv` / `datensatz_wide.parquet` — eine Zeile pro Segment
- `reliabilitaet.html` — der Reliabilitätsbericht (im Browser öffnen)
- `reports/…​.html` — pro Dokument ein farbiger Report
- `methodenbericht.md` — ein automatisch erzeugter Methodenbericht
- `zeitreihe.csv` / `zeitreihe.parquet` — die monatliche Zeitreihe (das Beispiel nutzt eine Monatsachse)
- `log/` — die Rohantworten der Modelle und Config-/Codebuch-Snapshots, sodass jede Zahl rückverfolgbar ist

**Du willst einen Übereinstimmungswert sehen?** Ein Krippendorff's Alpha braucht mindestens zwei Coder. Das Beispiel enthält nur ein Modell, daher weist `analyze` das Alpha als *nicht verfügbar* aus (nur ein Coder). Um eine Zahl zu sehen, öffne `projekte/demo/config.yaml`, entferne das führende `#` vor dem zweiten Modellblock (`uni-modell`) und wiederhole die Schritte 4 und 5. Mit `--mock` werden beide Modelle zu Offline-Platzhaltern, das resultierende Alpha ist also bedeutungslos (Mock-Antworten sind praktisch zufällig) — es zeigt aber, wie der Wert berechnet und ausgewiesen wird. Bei echten Daten ist der berichtbare Wert der Vergleich **deiner menschlichen Prüfung** mit den Modellen; Übereinstimmung **zwischen** KI-Modellen ist stets nur „Konsistenz zwischen Modellen", nie ein Nachweis von Richtigkeit. Die [Methodik-Seite](docs/methode.de.md) erklärt, warum.

Für ein echtes Projekt startest du stattdessen die Oberfläche (`streamlit run app.py`) und folgst dem Assistenten.

---

## Glossar

| Begriff | Bedeutung |
|---|---|
| **Codebuch** | Deine Bewertungsanleitung: die Variablen und ihre Kategorien mit Definitionen und Beispielen, nach denen jeder Textabschnitt eingeordnet wird. |
| **Segment** | Der einzelne Textabschnitt, der eine Bewertung bekommt (je nach Einstellung vom ganzen Dokument bis zum einzelnen Absatz). |
| **Coder** | Wer bewertet — ein KI-Modell oder ein Mensch. |
| **Krippendorff's Alpha** | Eine Maßzahl (meist 0–1), wie stark mehrere Coder übereinstimmen, zufallskorrigiert. Werte ≥ 0,80 gelten üblicherweise als belastbar, 0,667–0,80 nur für vorsichtige Schlüsse. Die wichtigen Einschränkungen stehen auf der [Methodik-Seite](docs/methode.de.md). |
| **Intercoder-Reliabilität** | Die allgemeine Idee, zu messen, wie konsistent verschiedene Coder dieselben Kategorien vergeben; Krippendorff's Alpha ist eine Art, sie zu quantifizieren. |
| **API-Schlüssel** | Dein persönliches Passwort für einen KI-Dienst; kommt in die Datei `.env`, nie auf GitHub. |
| **Prompt** | Die Anweisung, die kodiak aus deinem Codebuch baut und der KI schickt (ein System-Teil mit Rolle und Codebuch, ein User-Teil mit dem Segment). |

---

## FAQ & Problemlösung

**Der Verbindungstest ist rot.**
Prüfe die API-Adresse (`base_url`) und den Schlüssel. Bei Uni-Diensten: Bist du im Uni-Netz oder per VPN verbunden? Stelle sicher, dass der Schlüssel in `.env` steht und der Variablenname zum `key_env` in der `config.yaml` passt.

**„Ollama-Modell nicht gefunden" / Ollama-Fehler.**
Läuft Ollama? Starte es (`ollama serve`) und lade das Modell einmalig (`ollama pull <modell>`, z. B. `ollama pull mistral-small`). Die Modell-ID in kodiak muss zum geladenen Namen passen.

**`.env` fehlt / „kein Schlüssel".**
Kopiere `.env.example` zu `.env` und trage deine Schlüssel ein, oder gib den Schlüssel in Schritt 5 des Assistenten ein (der `.env` für dich schreibt). Lokale Ollama-Modelle brauchen keinen Schlüssel. Eine fehlende `.env` führt zu einem freundlichen Hinweis, nicht zum Absturz.

**Was kostet das?**
Das Tool selbst ist kostenlos. API-Anbieter rechnen pro Textmenge ab — kodiak zeigt vor jedem Lauf eine **Kostenschätzung** (der `code`-Befehl gibt sie aus; der Assistent zeigt sie in Schritt 7). Hat ein Modell keine Preise hinterlegt, steht dort *unbekannt*. Du kannst ein hartes Limit setzen (`codierung.kostenlimit_eur` in `config.yaml`); der Lauf stoppt sauber, wenn es überschritten würde (mit `--trotzdem` überstimmbar). **Lokale Ollama-Modelle kosten nichts.**

**Welche Datei gehört in welchen Ordner?**
Deine Eingabedaten (CSV, `.docx` oder `.txt`) kommen in den Ordner `daten/eingang/` des Projekts. Deine Einstellungen liegen in `config.yaml` und `codebuch.yaml` im Projektwurzelverzeichnis, deine API-Schlüssel in `.env`. Alle Outputs landen in `ergebnisse/`. Außerhalb deines Projektordners musst du nie etwas anfassen.

**Kann ich offline / ohne API arbeiten?**
Ja. Nutze Ollama für echte lokale Modelle oder das Flag `--mock` (ein deterministischer Platzhalter), um den Ablauf ganz ohne Modell auszuprobieren.

---

## Wissenschaftliche Methodik

Wie kodiak Reliabilität misst, wie Krippendorff's Alpha zu interpretieren ist, was das Tool methodisch leistet und was **nicht**, die verbindliche Blindheits-Regel für die Prüfstichprobe, die Pflicht-Kontrolle des Relevanzfilters, das diagnostische Prompt-Stabilitätsmodul, die bekannten Limitationen und ein Zitiervorschlag stehen auf der Methodik-Seite:

**→ [`docs/methode.de.md`](docs/methode.de.md)** (Deutsch) · [`docs/methode.md`](docs/methode.md) (Englisch)

Eine Regel gilt durchgängig: **Mensch × KI-Übereinstimmung auf der Zufallsstichprobe ist die primäre berichtbare Kennzahl. Übereinstimmung zwischen KI-Modellen ist nur „Konsistenz zwischen Modellen" und nie ein Nachweis von Validität oder Reliabilität** — KI-Modelle machen korrelierte Fehler, hohe Übereinstimmung zwischen ihnen kann also schlicht bedeuten, dass sie denselben Bias teilen.

---

## Zitieren

Wenn du kodiak in deiner Forschung nutzt, zitiere es bitte. Das Repository enthält eine Datei [`CITATION.cff`](CITATION.cff) — auf GitHub liefert der Knopf *„Cite this repository"* in der Seitenleiste einen fertigen BibTeX- oder APA-Eintrag. Ein zitierbarer Zenodo-DOI kommt nach dem ersten archivierten Release hinzu.

---

## Mitwirken

Beiträge sind willkommen. Lies den Bauplan (`docs/PROJEKTPLAN.md`) und die Konventionen (`CLAUDE.md`) und dann [`CONTRIBUTING.md`](CONTRIBUTING.md) für das Entwicklungs-Setup und dafür, wie man z. B. einen neuen Importer ergänzt. Issues und Pull Requests sind willkommen; bitte beachte auch den [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## Lizenz

MIT — siehe [LICENSE](LICENSE).

Mitwirkende: Noah Schmidt, [Yannick Diehl](https://github.com/YannickDiehl).
