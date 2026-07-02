# kodiak

**KI-gestützte Inhaltsanalyse mit Reliabilitätsprüfung** — codiere große Textmengen mit mehreren KI-Modellen gleichzeitig und miss, wie gut sie übereinstimmen.

![Workflow](docs/assets/workflow.svg)

kodiak läuft komplett auf deinem Rechner, ist kostenlos und Open Source. Du brauchst keine Programmierkenntnisse: Eine Weboberfläche führt dich durch alle Schritte.

> **Status: In Entwicklung** — dieses Repository enthält aktuell das Projektgerüst und den vollständigen Bauplan (`docs/PROJEKTPLAN.md`). Die Implementierung folgt den dort definierten Milestones M1–M5.

## Was macht kodiak?

1. **Importieren** — deine Texte (CSV, Word, Textdateien oder direkt Bundestagsreden) werden eingelesen und in Analyseabschnitte zerlegt
2. **Codieren** — mehrere KI-Modelle deiner Wahl (Uni-Server, DeepSeek, OpenAI, lokales Ollama …) bewerten jeden Abschnitt nach deinem Codebuch — mit wörtlichen Belegstellen und Begründung
3. **Prüfen** — du codierst eine Stichprobe selbst (blind), das Tool vergleicht alle Coder
4. **Auswerten** — Krippendorff's Alpha, farbige Text-Reports, sauberer Datensatz für R/SPSS/Python

## Was du brauchst

- [ ] Einen Computer (Windows, macOS oder Linux)
- [ ] Python 3.11 oder neuer ([Download](https://www.python.org/downloads/))
- [ ] Zugang zu mindestens einer KI: ein API-Schlüssel (z. B. eurer Uni-KI oder DeepSeek) **oder** [Ollama](https://ollama.com) für kostenlose lokale Modelle

## Installation

```bash
git clone https://github.com/<user>/kodiak.git
cd kodiak
pip install -r requirements.txt
streamlit run app.py
```

Es öffnet sich ein Browserfenster — der Einrichtungsassistent führt dich durch alles Weitere.

<!-- TODO (M5): Windows-/macOS-spezifische Schritt-für-Schritt-Anleitung mit Screenshots -->

## Schritt für Schritt

<!-- TODO (M5): pro Onboarding-Schritt ein Screenshot + 2-3 Sätze, siehe Plan §12 -->

| Schritt | Was passiert | Screenshot |
|---|---|---|
| 1. Projekt anlegen | Name vergeben, Ordner werden automatisch erstellt | *(folgt)* |
| 2. Daten wählen | Dateien in `daten/eingang/` legen oder Bundestags-Import | *(folgt)* |
| 3. Codebuch erstellen | Kategorien, Definitionen, Ankerbeispiele | *(folgt)* |
| 4. KIs verbinden | API-Adressen + Schlüssel, „Verbindung testen" | *(folgt)* |
| 5. Pilot & Codierung | erst 30 Testabschnitte, dann der ganze Korpus | *(folgt)* |
| 6. Selbst prüfen | Blind-Stichprobe in der Oberfläche codieren | *(folgt)* |
| 7. Ergebnisse | Alpha-Bericht, Reports, Datensatz-Export | *(folgt)* |

## In 10 Minuten zum ersten Ergebnis

Im Ordner `examples/` liegt ein Mini-Beispielprojekt (20 kurze Texte + fertiges Codebuch), mit dem du den kompletten Ablauf einmal durchspielen kannst. Anleitung folgt mit M5.

## Glossar

| Begriff | Bedeutung |
|---|---|
| **Codebuch** | Deine „Bewertungsanleitung": Kategorien mit Definitionen und Beispielen, nach denen jeder Text eingeordnet wird |
| **Segment** | Der einzelne Textabschnitt, der eine Bewertung bekommt |
| **Coder** | Wer bewertet — ein KI-Modell oder ein Mensch |
| **Krippendorff's Alpha** | Maßzahl (0–1), wie stark mehrere Coder übereinstimmen; Werte ≥ 0,8 gelten als gut |
| **API-Schlüssel** | Dein persönliches Passwort für einen KI-Dienst; kommt in die Datei `.env`, nie auf GitHub |
| **Prompt** | Die Anweisung, die das Tool aus deinem Codebuch baut und der KI schickt |

## FAQ & Problemlösung

<!-- TODO (M5): ausbauen -->

**Der Verbindungstest ist rot.** URL und Schlüssel prüfen; bei Uni-APIs: bist du im Uni-Netz/VPN?
**Ollama-Modell wird nicht gefunden.** Läuft Ollama? (`ollama serve`, dann `ollama pull <modell>`)
**Was kostet das?** Das Tool ist kostenlos. API-Anbieter rechnen pro Textmenge ab — kodiak zeigt vor jedem Lauf eine Kostenschätzung. Lokale Ollama-Modelle kosten nichts.

## Wissenschaftliche Methodik

Wie kodiak Reliabilität misst, was es methodisch leistet und was nicht, sowie ein Zitiervorschlag: siehe [`docs/methode.md`](docs/methode.md).

## Mitwirken

Projektplan lesen (`docs/PROJEKTPLAN.md`), Konventionen stehen in `CLAUDE.md`. Issues und Pull Requests willkommen.

## Lizenz

MIT — siehe [LICENSE](LICENSE).
