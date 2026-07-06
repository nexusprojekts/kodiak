# Publikationsplan kodiak

Stand: 2026-07-05. Grundlage: Deep Research zu Publikationswegen für Forschungssoftware (Quellen und Verifikation in `docs/BELASTBARKEITS_REVIEW.md` §6/§8). Dieser Plan ist eigenständig lesbar und enthält alles, was für die Publikation entschieden, vorbereitet und produziert werden muss.

## Strategie in einem Satz

Sofort zitierbar werden (Repo öffentlich + DOI), schnell ein Tool-Paper in der Zielcommunity platzieren (CCR), nach sechs Monaten offener Entwicklung die Qualitäts-Credentials holen (pyOpenSci → JOSS), optional später eine Validierungsstudie — alles ohne Publikationsgebühren.

## Phase 0 — sofort, unabhängig vom Entwicklungsstand

Das Wichtigste zuerst: **JOSS verlangt seit 2026, dass das Repo bei Einreichung länger als 6 Monate öffentlich ist**, mit über den Zeitraum verteilter Commit-Historie (automatische Checks; ein Code-Dump am Ende fällt durch). Jeder Tag Verzögerung verschiebt das JOSS-Fenster nach hinten. Außerdem besetzt quallmer (R, CRAN, Maerz & Benoit, JOSS-Paper in Vorbereitung; Stand Juli 2026: 38 GitHub-Stars, ~540 CRAN-Downloads/Monat) gerade dieselbe Nische im R-Ökosystem — die Python-Seite ist frei, aber das Fenster für „erstes integriertes Tool dieser Art" schließt sich.

Checkliste (Reihenfolge = Empfehlung):

| # | Artefakt | Status / Hinweis |
|---|---|---|
| 0.1 | Repo auf GitHub öffentlich stellen | startet die JOSS-6-Monats-Uhr; vorher `.gitignore` prüfen (`.env`, `projekte/` — CLAUDE.md „Niemals") |
| 0.2 | LICENSE (MIT) | liegt bereits im Repo ✓ |
| 0.3 | `CITATION.cff` im Root | GitHub rendert daraus „Cite this repository"; mit `cffconvert` validieren |
| 0.4 | Zenodo-GitHub-Integration aktivieren | jedes Release erhält Versions-DOI + einen Konzept-DOI; Achtung: existiert zusätzlich `.zenodo.json`, ignoriert Zenodo die CFF-Datei |
| 0.5 | `pyproject.toml` (ersetzt bloßes `requirements.txt` als Metadaten-Quelle) | Paketname siehe unten; SemVer/PEP 440, getaggte Releases + CHANGELOG |
| 0.6 | Erstes Release v0.x auf PyPI | „pip-installierbar" ist JOSS-Kriterium |
| 0.7 | GitHub Actions CI für die pytest-Suite | JOSS-Stufe „Good" verlangt Tests **mit** CI |
| 0.8 | `CONTRIBUTING.md` + `CODE_OF_CONDUCT.md` + Issue-Vorlagen | JOSS „community guidelines"; CODE_OF_CONDUCT ist pyOpenSci-Pflicht |
| 0.9 | AI-Entwicklungslog beginnen (`docs/dev/AI_LOG.md`) | siehe unten — nachträglich nicht rekonstruierbar |
| 0.10 | DOI-Badge + Zitiervorschlag in die README | Zitierbarkeit ab Tag 1, unabhängig von Journals |

**Paketname:** `kodiak` ist auf PyPI belegt (verwaistes Feature-Engineering-Paket, letzte Version 2017, Pre-Alpha). Optionen: (a) PEP-541-Antrag auf Namensübernahme (möglich bei verwaisten Projekten, dauert aber oft Monate, Ausgang offen) — parallel starten; (b) bis dahin unter `kodiak-qda`, `kodiak-analyse` o. ä. veröffentlichen (Import-Name kann trotzdem `kodiak` bleiben). Entscheidung vor 0.5/0.6 nötig.

**AI-Entwicklungslog (0.9) — nicht verhandelbar:** JOSS-Papers brauchen eine verpflichtende AI-Disclosure-Sektion; unvollständige Offenlegung gilt als Ethikverstoß. Da kodiak KI-gestützt entwickelt wird, ab sofort fortlaufend festhalten: welche Modelle/Tools (z. B. Claude-Modelle in Cowork/Claude Code) wofür (Architektur, Code, Tests, Doku), und wie Outputs verifiziert wurden (Review, Tests, Referenzwerte). Ein Absatz pro Meilenstein reicht; die Session-Prompt-Vorlage (`docs/dev/SESSION_PROMPT.md`) kann den Eintrag als Abschlussschritt miterzeugen.

## Phase 1 — Tool-Paper bei Computational Communication Research (nach M5)

**Venue:** CCR, Kategorie „Descriptions of novel tools and data sets", max. 4.000 Wörter, keine Publikationsgebühr, Zielgruppe = computationale Kommunikations-/Politikwissenschaft. Tool muss öffentlich zugänglich sein; Erst-Einreichung anonymisiert; Code-Beispiele/Screenshots erwünscht. Parallel-Preprint auf SocArXiv möglich (Anonymitätsregeln vor Einreichung prüfen).

**Gliederungsvorschlag (Englisch):**
1. *Statement of need* — Massen-Inhaltsanalyse mit LLMs ist methodisch heikel (Scheinreliabilität zwischen Modellen, LLM-Hacking, fehlende Validierung); existierende Werkzeuge decken jeweils nur Teilschritte ab.
2. *State of the field* — fairer Vergleich mit quallmer, gpt_annotate, LLMCode, promptr/rollama, Label Studio, QDA-Suiten (Tabelle aus `BELASTBARKEITS_REVIEW.md` §5 verdichten). quallmer explizit würdigen und abgrenzen.
3. *Design* — Pipeline Import→Segmentierung→Multi-Modell-Codierung→Blindprüfung→Reliabilität→Methodenbericht; die vier Alleinstellungsmerkmale: (a) Belegstellen-Validierung als hartes Gate, (b) erzwungene Blindheit + berichtbar/diagnostisch-Trennung, (c) Mensch×LLM als primäre Kennzahl mit P/R/F1 pro Kategorie, (d) Codebuch-Hash-Versionierung + Vollarchivierung; dazu Filter-False-Negative-Schätzung und optionales Prompt-Stabilitätsmodul.
4. *Worked example* — Referenzprojekt (Bundestagsreden) oder `examples/`-Projekt mit echten Zahlen.
5. *Availability* — Repo, PyPI, Zenodo-DOI, Doku.

**Voraussetzungen:** M5 fertig (README bilingual, Screenshots), Phase 0 komplett, mindestens das Beispielprojekt als nachvollziehbarer Durchlauf.

## Phase 2 — pyOpenSci → JOSS (frühestens 6 Monate nach 0.1)

**pyOpenSci** zuerst: konstruktives Peer-Review für Python-Pakete (Pflicht: OSI-Lizenz, CONTRIBUTING, CODE_OF_CONDUCT, Tests auf CI, Doku); nach Annahme **Fast-Track zu JOSS ohne zweites Review** — eine Review, zwei Credentials, beides kostenlos.

**JOSS-Gates, die kodiak erfüllen muss:** (1) Repo >6 Monate öffentlich mit kontinuierlicher Aktivität; (2) nachgewiesene Forschungsnutzung — „mindestens durch die Entwickler selbst": die BA-Arbeit zählt, sobald sie als Dokument/Preprint referenzierbar ist; externe Nutzer sind besser; (3) gute OSS-Praxis (Commit-Historie, Releases, Tests+CI, Doku, CONTRIBUTING, Governance-Erwartungen — bei Solo-Projekten werden mehrere Indikatoren verlangt); (4) iterative Entwicklung, kein Einmal-Dump.

**`paper.md`-Pflichtsektionen (JOSS, Stand 2026):** Summary · Statement of need · State of the field (inkl. Begründung „build vs. contribute" — warum kein quallmer-Beitrag: anderes Ökosystem, anderes Architekturmodell) · Software design · Research impact statement (realisierte Nutzung: BA-Arbeit, ggf. weitere) · **AI usage disclosure** (aus `AI_LOG.md` destillieren) · Referenzen (BibTeX).

**Nicht einreichen bei:** SoftwareX (1.560 USD APC) und MethodsX (1.380 USD) — bringen nichts, was JOSS+CCR nicht kostenlos liefern.

## Phase 3 — optional: Validierungsstudie

Separates Paper: LLM- vs. Human-Codierung über mehrere Korpora/Modelle/Sprachen, mit kodiak durchgeführt (Mensch×LLM-Alpha, P/R/F1 pro Kategorie, Prompt-Stabilität, Filter-Recall). Venues: *Behavior Research Methods* (erwartet empirische Validierung, prestigeträchtig), *Journal of Computational Social Science*, oder *Political Analysis*-Letter (dann mit methodischem Beitrag zugespitzt, z. B. Validität von LLM-Codierung ordinaler Skalen auf Parlamentsreden). Validierungspapers werden deutlich häufiger zitiert als Tool-Announcements und überzeugen Gutachter von Anwendungsstudien.

## Inhaltliche Anforderungen, die aus der Publikation zurück ins Tool wirken

Diese Punkte sind bereits als Entscheidungen im Projektplan verankert und müssen bis zur jeweiligen Phase umgesetzt sein: erweiterte Methodenbericht-Felder (Plan §9) vor Phase 1; englische Entwickler-Doku/README vor Phase 1; Tests+CI vor Phase 2; alle „Niemals"-Regeln (keine echten personenbezogenen Beispieldaten etc.) gelten für alles, was öffentlich geht.

## Zeitachse (relativ)

| Zeitpunkt | Aktion |
|---|---|
| Jetzt | Phase 0 komplett (1–2 Arbeitstage); PEP-541-Antrag für Namen parallel |
| Ab jetzt fortlaufend | offene Entwicklung (Issues, Releases, CHANGELOG), `AI_LOG.md` pflegen |
| Nach M5 | CCR-Einreichung + SocArXiv-Preprint |
| ≥ 6 Monate nach Repo-Öffnung | pyOpenSci-Einreichung, danach JOSS-Fast-Track |
| Nach BA-Abgabe | BA als Nutzungsnachweis in Research-impact-Statement; Phase 3 erwägen |

## Quellen-Kurzverweis

JOSS Submitting/Review Criteria inkl. Pre-Review-Screening und AI-Policy (joss.readthedocs.io; blog.joss.theoj.org 2026) · pyOpenSci Policies + JOSS-Partnerschaft (pyopensci.org) · CCR Submissions (journal.computationalcommunication.org) · Zenodo-GitHub (help.zenodo.org) · CITATION.cff (citation-file-format.github.io) · FORCE11 Software Citation Principles · PyPI-Namensrecherche 2026-07-05 (pypi.org/project/kodiak — belegt seit 2017) · quallmer-Kennzahlen: GitHub-API + cranlogs, 2026-07-05. Vollbelege in `docs/BELASTBARKEITS_REVIEW.md`.
