# Session-Prompt-Vorlage für kontextlose Weiterarbeit

Alles zwischen den Trennlinien kopieren, `<NUMMER>` ersetzen (optional die Paket-Zeile ausfüllen oder löschen), als erste Nachricht in einer frischen Session senden. Modell der Session: **Fable** (Orchestrator). Die Vorlage erzwingt, dass Implementierung an Opus-Subagents delegiert wird.

---

ultracode

Projekt **kodiak** — der ausgewählte Ordner ist das Repo-Root. Arbeite **Milestone M4 vollständig ab.


**Pflichtlektüre vor jeder Aktion, in dieser Reihenfolge:**
1. `CLAUDE.md` — Konventionen, Arbeitsstand, „Niemals"-Liste
2. `docs/PROJEKTPLAN.md` — maßgebliche Spezifikation: die §§ zum Milestone (§13 nennt den Umfang) plus §5 (Schema), §6 (Configs), §15 (Akzeptanzkriterien)
3. `docs/dev/M1_CONTRACT.md` — **nur §0 (Querschnitts-Konventionen) und §6 (verbindliche Nachträge)**; die übrigen Abschnitte nicht linear lesen, sondern gezielt nachschlagen, wenn ein Arbeitspaket bestehende M1-Module berührt (die relevanten Signaturen gehören dann wörtlich ins Subagent-Briefing, nicht dauerhaft in deinen Kontext). Alle dort fixierten Signaturen sind eingefroren.
4. Falls vorhanden: `docs/dev/M<NUMMER>_CONTRACT.md` aus früheren Sessions — dann dort weitermachen, nichts erneut bauen

Das Entscheidungslog `docs/dev/ENTSCHEIDUNGEN.md` ist **kein** Pflicht-Kontext: nur nachschlagen bei Widersprüchen zwischen Code und Plan oder bevor du eine bestehende Regel änderst.

**Rollenverteilung (strikte Token-Disziplin):**
- Du als Orchestrator (Fable) machst ausschließlich: Interface-Contract schreiben bzw. ergänzen (`docs/dev/M<NUMMER>_CONTRACT.md`, nach dem Muster von M1_CONTRACT.md: Signaturen, Datenflüsse, Testplan pro Modul, Wellen mit disjunktem Dateibesitz), Architektur- und Design-Entscheidungen, UI-/UX-Design (Layouts, Flows, alle deutschen UI-Texte), Arbeitspakete schneiden, Review und Abnahme jedes Subagent-Ergebnisses gegen Contract und Akzeptanzkriterien, Konfliktentscheidungen, Pflege von Entscheidungslog und Arbeitsstand in CLAUDE.md.
- **Sämtliche Implementierung, Tests und Routine-Doku delegierst du an Opus-Subagents** (Agent-Tool mit `model: "opus"`), parallel überall dort, wo der Dateibesitz disjunkt ist (Wellen-Muster wie in M1_CONTRACT.md §2: jeder Agent besitzt exklusiv sein Modul plus die zugehörige Testdatei).
- Codebase-Fragen beantwortest du nie durch eigenes Lesen ganzer Module: Explore-Agents nutzen, nur die Antwort verwerten.
- Jedes Subagent-Briefing ist self-contained: exakte Signaturen, Dateipfade, zu erfüllende Testfälle, deutsche Fehlermeldungs-/UI-Texte wörtlich, relevante Plan-§§ als Text im Briefing. Der Agent liest nur die in seinem Briefing genannten Dateien.

**Ablauf:**
1. Arbeitsstand in CLAUDE.md prüfen; bei teilweise fertigem Milestone nur die Lücken schließen.
2. Contract schreiben/vervollständigen und erst dann delegieren.
3. Wellenweise arbeiten; nach jeder Welle: Review der Diffs, `pytest` durch einen Subagent laufen lassen, Fehler an den verursachenden Agent zurückgeben (per SendMessage weiterführen, nicht neu spawnen), Integrationskonflikte selbst entscheiden.
4. Abschluss nur wenn: alle Akzeptanzkriterien aus Plan §15 für diesen Milestone erfüllt, `pytest` vollständig grün, End-to-End-Lauf mit Mock-LLM auf `examples/` funktioniert (bei UI-Milestones zusätzlich: `streamlit run app.py` startet fehlerfrei, manuelle Smoke-Beschreibung im Abschlussbericht).
5. CLAUDE.md aktualisieren (Milestone-Häkchen, „Aktueller Stand"-Absatz); neue Entscheidungen mit Datum und Begründung nach `docs/dev/ENTSCHEIDUNGEN.md`, ebenso Migrationsnotizen bei neuen Tabellen/Feldern. Am Ende: kompakter Abschlussbericht (was gebaut, was offen, welche Entscheidungen getroffen).

**Verbindlich:** Alle nutzerseitigen Texte (UI, CLI-Meldungen, Reports) ausschließlich über den i18n-Katalog `kodiak/i18n.py` — Englisch ist Default- und Referenzsprache, jeder neue Key wird sofort auch auf Deutsch gepflegt; Code, Kommentare, Commits Englisch; `pathlib` überall; nichts Projektspezifisches hartcodieren; DB-Schema nur additiv und nur mit Migrationsnotiz; die „Niemals"-Liste in CLAUDE.md gilt ausnahmslos.

---

## Hinweise zur Verwendung

- **Ein Milestone pro Session.** Bei sehr großen Milestones (M2, M3) lieber zweimal starten: erst „nur Contract + Welle 0/1", dann „Rest laut Contract" — die Vorlage deckt beides über die optionale Paket-Zeile ab.
- Die Vorlage setzt voraus, dass `CLAUDE.md` gepflegt ist — sie ist das einzige Gedächtnis zwischen Sessions. Abschlussschritt 5 ist deshalb nicht optional.
- Reihenfolge der Milestones: M2 → M3 → M4 → M5 (Abhängigkeiten: M3 braucht die UI-Basis aus M2; M4-Methodenbericht braucht M3-Metriken; M5 härtet alles).
