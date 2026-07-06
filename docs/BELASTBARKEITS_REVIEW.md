# Belastbarkeits-Review: kodiak im Licht des Forschungsstands (2023–2026)

Stand: 2026-07-05. Grundlage: Deep Research über ~45 Quellen (Methodenliteratur zu LLM-Annotation, Kritik-/Replikationsliteratur, Tool-Landschaft, Publikationswege, Reporting-Standards); die tragenden Behauptungen wurden adversarial gegen die Primärquellen verifiziert. Bezugspunkt ist der Design-Stand aus `PROJEKTPLAN.md` und `docs/dev/M1_CONTRACT.md` (M1 abgeschlossen).

---

## 1. Kurzfazit

Das Design von kodiak ist ungewöhnlich nah am Stand der Forschung. Die Kernentscheidungen — Validierung gegen ein menschliches Gegensample mit demselben Codebuch, Blindcodierung, strikte Trennung berichtbar/diagnostisch, wörtliche Belegstellen als hartes Validitätskriterium, Prompt-Versionierung, Vollarchivierung, Temperature 0 mit k>1-Wiederholungen, Pilotmodus — entsprechen fast eins zu eins dem, was die Methodenliteratur 2023–2026 fordert. Kein anderes gefundenes Tool kombiniert diese Elemente in einer Pipeline; die Belegstellen-Validierung als hartes Gate hat in dieser Form kein anderes Tool.

Drei Dinge müssen sich aber ändern, damit das Tool wissenschaftlich voll verteidigbar ist:

1. **Interpretations-Korrektur (konzeptionell, wichtigster Punkt):** Alpha *zwischen* LLMs darf nie als Validitätsnachweis gerahmt werden — LLMs machen korrelierte Fehler, hohe Übereinstimmung zwischen Modellen ist deshalb Scheinreliabilität. Primäre berichtbare Kennzahl ist Mensch×LLM auf der Zufallsstichprobe; LLM×LLM ist Konsistenz-Diagnostik. Das ist eine Umrahmung in Reports, Methodenbericht und Doku, kaum Code.
2. **Fehlende Validierungsmetriken:** Alpha allein reicht nicht. Die Literatur verlangt klassensensitive Metriken (Precision/Recall/F1 pro Kategorie, Konfusionsmatrix) gegen das menschliche Sample — Accuracy/Agreement können hoch sein, während einzelne Kategorien katastrophal codiert werden.
3. **Reporting-Lücken:** Der geplante Methodenbericht muss um einige inzwischen als Pflicht geltende Angaben erweitert werden (exakte Modellversion + Abrufdaten, Seeds, Quantisierung bei Ollama, *alle* getesteten Prompt-Versionen, Begründung der Modellwahl, Datenschutz-Absatz).

Publizierbar ist das Tool auf einem klaren, kostenlosen Pfad: sofort Repo öffnen + Zenodo-DOI (die JOSS-6-Monats-Uhr läuft ab Veröffentlichung), Tool-Paper bei *Computational Communication Research*, später pyOpenSci→JOSS. Details in §6.

---

## 2. Was bereits dem Stand der Forschung entspricht

| kodiak-Designentscheidung | Anforderung der Literatur |
|---|---|
| Manuelles Gegensample, blind, mit demselben Codebuch (Plan §8.6) | Validierung gegen menschliche Expert:innen-Labels ist Pflicht, pro Task und Korpus; Mensch und LLM müssen dasselbe Codebuch nutzen, sonst klafft eine Konzeptlücke (Pangakis et al. 2023; Törnberg 2024; Reiss 2023) |
| Zufallsstichprobe berichtbar, Dissens-Fälle nur diagnostisch (Plan §8.7, CLAUDE.md „Niemals") | Nur zufällige/repräsentative Samples liefern berichtbare Reliabilität (Krippendorff 2019; Lacy et al. 2015). Zusatznutzen: die geschichtete Zufallsstichprobe mit bekannten Ziehungswahrscheinlichkeiten (Largest-Remainder) ist genau das, was DSL-Biaskorrektur (Egami et al. 2023) als Input braucht |
| Wörtliche Belegstellen, programmatisch validiert, sonst `valid=false` | Kein anderes Tool erzwingt das; die Literatur empfiehlt Evidence-Spans und Halluzinations-Guards (ChatQDA-Empfehlungen 2026; LLMCode entfernt halluzinierte Zitate nur in Reports) |
| Temperature 0 Default + Hinweis auf Nicht-Determinismus + k>1 | Temp 0 wird empfohlen (Törnberg 2024), Wiederholungsläufe zur Konsistenzmessung ebenfalls (Pangakis et al.: ≥3 Läufe; Reiss 2023) |
| Prompt-Versionierung per Hash über Template + Roh-Codebuch | Exakte Prompts verbatim, versioniert, reproduzierbar — Kernforderung aller Reporting-Checklisten (GUIDE-LLM 2026; ODISSEI-Guide 2026) |
| Pilotmodus vor Vollcodierung, danach eingefrorenes Codebuch | Validierung muss auf Held-out-Daten *nach* Einfrieren des Prompts erfolgen; Prompt-Tuning auf Validierungsdaten ist unzulässig (Törnberg 2024; Pangakis et al. 2023) |
| Vollarchivierung (Rohantworten JSONL, Config-/Codebuch-Snapshots) | Maschinenlesbare Logs pro Call (Prompt, Modell, Parameter, Timestamp, Rohoutput) sind exakt die ODISSEI-Empfehlung |
| Ollama/lokale Modelle als gleichberechtigte Provider | Die Literatur bevorzugt offene, lokal laufende, exakt versionierte Modelle — nur sie sind bei Temp 0 wirklich deterministisch (Barrie/Palmer/Spirling 2026; Spirling 2023; Ollion et al. 2024) |
| Bootstrap-CI für Alpha, ordinal/nominal nach Variablentyp | Alpha pro Variable mit 95%-Bootstrap-CI ist der geforderte Standard (Marzi et al. 2024; Zapf et al. 2016) |
| Mock-Coder strikt getrennt (`<name> (mock)`) | Kontaminationsschutz zwischen Test- und Echtdaten — gute Praxis, keine explizite Literaturforderung |

Die Schwellenwert-Konvention, die `docs/methode.md` dokumentieren soll: α ≥ .80 belastbar, .67–.80 nur für vorsichtige Schlüsse, < .67 unbrauchbar (Krippendorff 2019, kodifiziert in Marzi et al. 2024).

---

## 3. Der kritischste Punkt: Inter-LLM-Alpha ist keine Validitätsevidenz

Das Design behandelt mehrere LLMs als unabhängige Codierer und berechnet Alpha zwischen ihnen — analog zu menschlichen Codiererteams. Diese Analogie ist die verwundbarste Stelle des gesamten Ansatzes, und jeder methodisch fitte Gutachter wird sie angreifen:

**LLMs machen korrelierte Fehler.** Kim, Garg, Peng & Garg (ICML 2025) zeigen über 350+ Modelle: „models agree 60% of the time when both models err" — und die Fehlerkorrelation ist bei großen, akkuraten Modellen *höher*, selbst über verschiedene Anbieter und Architekturen hinweg („algorithmic monoculture"). Menschliche Codierer sind unabhängige Messinstrumente mit unkorrelierten Idiosynkrasien; Frontier-LLMs sind es nicht — sie sind auf überlappenden Daten trainiert und konvergieren auch darin, *was* sie falsch codieren. Hohes Alpha zwischen drei LLMs kann also schlicht bedeuten: alle drei teilen denselben Bias.

**Konsequenzen für kodiak** (fast ausschließlich Framing, kaum Code):

- Die **primäre berichtbare Kennzahl** ist Mensch×LLM-Alpha auf der Zufallsstichprobe. LLM×LLM-Alpha wird in allen Reports, im Methodenbericht und in `docs/methode.md` konsequent als „Konsistenz zwischen Modellen" bezeichnet, nie als „Reliabilität" im validierenden Sinn — mit einem erklärenden Satz zu korrelierten Fehlern.
- `analyze` sollte **warnen, wenn nur LLM×LLM-Alpha existiert** (keine Human-Codings vorhanden): „Ohne menschliches Gegensample ist keine Validitätsaussage möglich."
- Das **Konsenslabel** (Modalwert/Median über Modelle) verstärkt geteilten Bias statt ihn auszumitteln, wenn die Fehler korreliert sind. Der Plan kennzeichnet Konsens bereits als abgeleitete Größe (§9) — das reicht, sollte aber in der Doku explizit mit dieser Begründung versehen werden.
- Positiv wenden: Modellvielfalt bleibt sinnvoll — als *Robustheitscheck* (divergieren Modelle, ist das ein Warnsignal) und zur Dissens-Identifikation für die menschliche Prüfung. Nur die Beweislast-Rhetorik muss stimmen.

---

## 4. Lücken und konkrete Verbesserungen

### 4.1 Klassensensitive Validierungsmetriken (wichtigste Code-Lücke)

Pangakis et al. (2023) replizierten 27 Annotationsaufgaben: Median-Accuracy 0.850 sah gut aus, aber **9 von 27 Tasks hatten Precision oder Recall unter 0.5**. Alpha und Prozent-Übereinstimmung verstecken genau das — besonders bei schiefen Kategorienverteilungen (im Referenzprojekt wird Stufe 3 „Weitgehende Akkommodation" mutmaßlich selten sein; ein Modell, das sie nie vergibt, kann trotzdem hohes Alpha erreichen).

**Maßnahme:** `reliability.py` erweitern: pro Variable und pro Modell gegen die Human-Codings der Zufallsstichprobe eine Konfusionsmatrix plus Precision/Recall/F1 **pro Kategorie** berechnen und in `reliabilitaet.html`/Methodenbericht ausweisen. (Konfusionsmatrizen sind für M3 ohnehin geplant — die per-Kategorie-Metriken gegen den Menschen sind der fehlende Teil.)

### 4.2 Dimensionierung des Gegensamples

Der Default `stichprobe_prozent: 12` ist eine Prozentlogik; die Literatur denkt in absoluten Zahlen: **250–1.250 zufällige Einheiten** (Pangakis et al., Fn. 7; mehr bei seltenen Kategorien) bzw. als praktisches Minimum **20–30 Einheiten pro Kategorie** (Törnberg 2024), codiert von **mindestens zwei** Fachexpert:innen (nicht Hilfskräften). Bei einem kleinen Korpus sind 12 % zu wenig, bei einem riesigen unnötig viel.

**Maßnahme:** Zusätzlich zu `stichprobe_prozent` ein `stichprobe_min_n` (Default z. B. 250) einführen; `review` warnt, wenn das gezogene Sample unter 20 Beobachtungen in einer erwartbaren Kategorie bleibt oder nur ein menschlicher Codierer existiert. UI/Doku empfehlen ≥2 menschliche Codierer (dann ist auch Mensch×Mensch-Alpha als Benchmark berechenbar — der beste Maßstab dafür, was auf diesem Material überhaupt erreichbar ist).

### 4.3 Prompt-Stabilität (Inter-Prompt-Reliabilität)

kodiak misst Intra-Coder-Konsistenz (k>1) und Inter-Modell-Konsistenz — aber nicht, wie stabil die Ergebnisse gegenüber **Paraphrasen des Prompts** sind. Baumann et al. (2025, „LLM Hacking", 13 Mio. Labels über 37 Tasks): „with just a handful of prompt paraphrases, virtually anything can be presented as statistically significant"; falsche Schlussfolgerungen in ~31 % der Hypothesen selbst mit State-of-the-Art-Modellen. Barrie/Palaiologou/Törnberg (2024) liefern mit „Prompt Stability Scoring" das Verfahren: Paraphrasen generieren, Subsample codieren, Alpha über Paraphrasen berechnen.

**Maßnahme (neues Feature, Vorschlag M4/M5):** `kodiak stability`-Kommando: n Paraphrasen des System-Prompt-Skeletts (Codebuch-Definitionen bleiben wörtlich fix!) auf einem Subsample laufen lassen, Alpha über Paraphrasen ausweisen. Selbst als rein optionaler Robustheitscheck ist das ein starkes Verteidigungsargument — und ein Alleinstellungsmerkmal.

### 4.4 Schutz vor „LLM-Hacking": alle Konfigurationen offenlegen

Die `prompt_versions`-Tabelle speichert bereits jede Codebuch-Iteration. Der Methodenbericht sollte **alle** jemals erzeugten Prompt-Versionen mit Zeitstempel und (falls codiert) Pilot-Alpha listen — nicht nur die finale. Das dokumentiert den Suchprozess und ist das wirksamste Gegenmittel gegen den Verdacht selektiven Berichtens (Analogie zu p-Hacking; Baumann et al. 2025; Carlson & Burbano 2026). Zusätzlich in `docs/methode.md`: Empfehlung, Codebuch + Prompt vor der Feldphase zu präregistrieren (OSF), was der Pilotmodus-Workflow ohnehin nahelegt.

### 4.5 Nicht-Determinismus und Reproduzierbarkeit ehrlich dokumentieren

Barrie/Palmer/Spirling (2026) zeigen empirisch: **Temperature 0 macht proprietäre API-Modelle nicht deterministisch** (Korrelationen zwischen identischen Läufen 0.8–1.0, unvorhersehbar), während **offene Modelle lokal bei Temp 0 perfekt replizieren**. Zudem werden API-Modelle geräuschlos aktualisiert und abgeschaltet (Chen et al. 2023: GPT-4-Verhalten änderte sich binnen drei Monaten drastisch; Modell-Deprecation mitten in Studien ist dokumentiert).

**Maßnahmen:**

- Doku-Empfehlung: Für publikationskritische Läufe offene Modelle (Ollama/vLLM/Uni-Hosts) als Default; API-Modelle nur mit expliziter Begründung (Palmer/Smith/Spirling 2024) und idealerweise mit einem mitvalidierten Open-Weight-Backup-Modell, damit die Pipeline eine Modell-Abschaltung überlebt.
- Logging erweitern: bei Ollama **Modell-Digest/Hash und Quantisierung** in `coders.params_json` aufnehmen; `seed` mitschicken und loggen, wo der Provider es unterstützt; das Abrufdatum pro Run steht schon in `runs` — der Methodenbericht muss es ausweisen.

### 4.6 Downstream-Inferenz: Limitation benennen, Anschluss dokumentieren

Egami et al. (2023): Werden LLM-Labels direkt in Regressionen verwendet, entsteht **substanzieller Bias selbst bei 80–90 % Accuracy** (Coverage eines 95%-CI fiel auf 40 %). kodiak macht bewusst keine Statistik (Nichtziel §14) — aber der Limitationen-Baustein des Methodenberichts und `docs/methode.md` müssen diese Gefahr benennen und auf Korrekturverfahren (Design-based Supervised Learning) verweisen. Praktisch wertvoll: dokumentieren, dass kodiaks Zufallsstichprobe mit bekannten Ziehungswahrscheinlichkeiten + Export der Human-Labels exakt die Inputs sind, die DSL braucht. Das verwandelt eine Schwäche in ein Feature („DSL-ready Export").

### 4.7 Trainingsdaten-Kontamination und Positions-Bias

Bundestagsprotokolle sind vollständig offene Daten und mit an Sicherheit grenzender Wahrscheinlichkeit in den Trainingsdaten aller großen Modelle — das betrifft potenziell auch publizierte menschliche Codierungen ähnlicher Korpora. Der geplante Limitationen-Baustein deckt das ab; zusätzlich empfiehlt die Literatur, Korpusteile vor/nach dem Modell-Trainingscutoff getrennt zu validieren (Törnberg 2024).

Daneben dokumentiert die Literatur **Positions- und Reihenfolge-Effekte** (Schwankungen von 13–85 Prozentpunkten je nach Antwortoptionen-Reihenfolge in Multiple-Choice-Settings). kodiak enumeriert Kategorien in fester Codebuch-Reihenfolge. **Maßnahme (optionaler Robustheitsmodus):** Kategorien-Reihenfolge pro Aufruf randomisieren und prüfen, ob sich die Verteilung verschiebt — als Pilot-Diagnostik, nicht als Default (die feste Reihenfolge ist bei Ordinalskalen inhaltlich begründet; genau das im Methodenbericht sagen).

### 4.8 Sprach- und Längenrisiko

Heseltine & Clemm von Hohenberg (2024, u. a. deutsche politische Texte): GPT-4 sehr genau bei kurzen Texten, aber „performance drops for longer news articles, and very slightly for non-English text". Lange deutsche Redeabschnitte kombinieren beide Risikofaktoren. **Maßnahme:** Segmentlängen-Verteilung in den Methodenbericht aufnehmen; in der Doku empfehlen, die Validierung nach Subgruppen (Zeitraum, Segmentlänge) getrennt anzusehen — die Stratum-Infrastruktur existiert bereits.

### 4.9 Datenschutz und Ethik

Für das Referenzprojekt (öffentliche Parlamentsreden) unkritisch, aber kodiak ist generisch: Nutzer werden Interviews, Briefe, Social-Media-Daten an APIs schicken. **Maßnahme:** Onboarding-Hinweis + Doku-Abschnitt: personenbezogene/sensible Daten nicht an Dritt-APIs ohne Rechtsgrundlage (DSGVO; EDPB-Guidance 2025); lokale Modelle als datenschutzfreundliche Alternative prominent nennen; Methodenbericht bekommt einen Datenverarbeitungs-Absatz (welcher Anbieter, welche Daten, wann).

### 4.10 Kleinere Punkte

Die deterministische, regelbasierte Segmentierung umgeht das Unitizing-Reliabilitätsproblem (Krippendorffs uα) elegant — als bewusste Entscheidung im Methodenbericht ausweisen. Prozent-Übereinstimmung als Zweitmaß ist korrekt; bei schiefen Verteilungen zusätzlich die Kategorien-Randverteilungen pro Coder ausweisen (macht Degeneration sichtbar). Die „Warnung bei <3 Codierern" (Onboarding Schritt 5) sollte um den Hinweis ergänzt werden, dass mehr LLMs *kein* Ersatz für das menschliche Sample sind (§3).

---

## 5. Tool-Landschaft: Wo kodiak steht

Die Recherche fand kein Tool, das kodiaks Pipeline abdeckt. Die relevantesten Nachbarn:

| Tool | Was es macht | Was kodiak anders/zusätzlich macht |
|---|---|---|
| **quallmer** (R, CRAN; Maerz & Benoit 2026) | Engster Verwandter: Codebuch-Workflow, Multi-Provider inkl. Ollama, Alpha/Kappa zwischen Modellen (`qlm_compare`), Validierung gegen Human-Gold (`qlm_validate`), Audit-Trail. JOSS-Paper in Vorbereitung | Keine Belegstellen-Validierung, keine Korpus-/Segmentverwaltung, kein Resume, keine Blindcodierungs-UI, keine berichtbar/diagnostisch-Trennung, keine Zeitaggregation |
| **gpt_annotate** (Python; Pangakis & Wolken) | Wiederholte Läufe desselben Modells → Konsistenz-Score + Modal-Label, Metriken gegen Human-Labels | Nur OpenAI, ein Modell, kein Alpha, keine Persistenz/Resume, kein Paket |
| **LLMCode** (Python; Aalto) | Human-LLM-Alignment-Metriken (IoU/Hausdorff), entfernt halluzinierte Zitate in Theme-Reports | Kein hartes Beleg-Gate pro Codierung, kein Multi-Modell-Alpha, qualitativ-induktiv orientiert |
| **Label Studio Prompts** (kommerziell) | Prompt-Versionierung + Evaluation gegen Ground-Truth, Auto-Labeling | ML-Labeling-Framing, keine Inhaltsanalyse-Methodik, kein Alpha |
| **MAXQDA/ATLAS.ti/NVivo AI** | KI-Vorschläge in manueller Codier-UI, ein Anbieter-Modell | Keine Multi-Modell-Reliabilität, keine Validierungsmetriken der KI selbst |

**Alleinstellungsmerkmale von kodiak** (für „State of the field" im Paper): (a) wörtliche Belegstellen-Validierung als hartes Validitätsgate pro Codierung; (b) durchgehende Pipeline Import→Segmentierung→Multi-Modell-Codierung mit Resume→Blindprüfung→Reliabilität→Methodenbericht; (c) strukturell erzwungene Trennung berichtbar/diagnostisch; (d) Prompt-Version = Hash über Codebuch (Reproduzierbarkeit nach Codebuch-Revert).

**Strategische Warnung:** quallmer besetzt diese Nische gerade im R-Ökosystem und bereitet ein JOSS-Paper vor. Die Python-Seite ist frei, aber das Zeitfenster für „erstes integriertes Tool dieser Art" ist nicht unbegrenzt. Früh öffentlich werden zählt doppelt (siehe §6).

---

## 6. Publikationsstrategie

### Schritt 0 — sofort, kostenlos, startet die Uhr

JOSS hat 2026 harte Screening-Gates eingeführt: Das Repo muss **mehr als 6 Monate öffentlich** sein mit über den Zeitraum verteilter Entwicklungsaktivität (automatisierte Commit-Verteilungs-Checks; ein Code-Dump fällt durch), es braucht **nachgewiesene Forschungsnutzung** (die eigene BA-Arbeit zählt: „at minimum by the developers themselves"), und das Paper braucht eine **verpflichtende AI-Disclosure-Sektion** — für ein KI-gestützt entwickeltes Tool heißt das: ab jetzt dokumentieren, welche Modelle/Tools wie eingesetzt wurden und wie Outputs verifiziert wurden. Unvollständige Offenlegung behandelt JOSS als Ethikverstoß.

Konkret: Repo öffentlich machen (LICENSE/MIT liegt schon im Repo), `CITATION.cff` anlegen, Zenodo-GitHub-Integration aktivieren (jedes Release bekommt einen Versions-DOI + Konzept-DOI), `pyproject.toml` statt nur `requirements.txt`, v0.x auf PyPI, GitHub Actions CI für die bestehende pytest-Suite, CHANGELOG + getaggte Releases. Damit ist das Tool ab Tag 1 formal zitierbar — unabhängig von jedem Journal.

### Schritt 1 — Tool-Paper bei Computational Communication Research

CCR publiziert „Descriptions of novel tools and data sets" (≤ 4.000 Wörter), ohne Publikationsgebühr, mit exakt der Zielgruppe (computationale Kommunikations-/Politikwissenschaft). Schnellster Weg zu einem zitierbaren Journal-Artikel. Parallel Preprint auf SocArXiv möglich.

### Schritt 2 — pyOpenSci → JOSS (nach ~6 Monaten offener Entwicklung)

pyOpenSci-Review (verlangt zusätzlich CODE_OF_CONDUCT.md und CONTRIBUTING.md) mit anschließendem JOSS-Fast-Track: eine Review, zwei Credentials, beides kostenlos. Direkteinreichung bei JOSS geht auch; SoftwareX (1.560 USD APC) und MethodsX bieten nichts, was JOSS+CCR nicht kostenlos liefern.

### Schritt 3 — optional: Validierungsstudie

Ein separates Paper (LLM- vs. Human-Codierung über mehrere Korpora/Modelle, mit kodiak durchgeführt) in *Behavior Research Methods*, *Journal of Computational Social Science* oder als *Political Analysis*-Letter. Validierungspapers werden deutlich häufiger zitiert als Tool-Announcements und sind das, was skeptische Gutachter von Anwendungsstudien überzeugt.

### Sprachfrage

Deutsche UI und deutsche Nutzerdoku sind für die Zielgruppe (deutschsprachige Sozialwissenschaften) ein Feature. Für internationale Adoption und jede Journal-Review sind aber **englische Entwickler-Doku und ein englisches README** (oder bilinguale README) Voraussetzung — Reviewer müssen installieren, verstehen und testen können. Empfehlung: README bilingual, `docs/methode.md` zweisprachig oder englisch mit deutscher Fassung.

---

## 7. Priorisierte Maßnahmen

| Prio | Maßnahme | Aufwand | Verortung |
|---|---|---|---|
| **P1** | Interpretations-Reframing: Mensch×LLM = primär, LLM×LLM = „Konsistenz"; Warnung in `analyze` ohne Human-Codings; Konsens-Kaveat | klein (Texte, 1 Warnung) | M3-Reports, `docs/methode.md`, Methodenbericht M4 |
| **P1** | Per-Kategorie Precision/Recall/F1 + Konfusionsmatrix Modell↔Mensch | mittel | `reliability.py`, M3/M4 |
| **P1** | `stichprobe_min_n` + Warnungen (Mindest-n pro Kategorie, ≥2 menschliche Codierer empfohlen) | klein | `config.py`, `review`, M3 |
| **P1** | Methodenbericht-Erweiterung: exakte Modellversionen, Abrufdaten, Seeds, Ollama-Digest/Quantisierung, *alle* Prompt-Versionen, Modellwahl-Begründung, Datenschutz-Absatz, Limitationen inkl. Downstream-Bias/DSL-Verweis + Kontamination | mittel | `reports.py`, M4 |
| **P2** | Prompt-Stabilitätsmodul (Paraphrasen-Alpha auf Subsample) | mittel–groß | neues Kommando, M5 (final, Plan §8.9/§13) |
| **P2** | Ollama-Digest + Seed ins Coder-Logging; Open-Weight-Empfehlung + Backup-Modell-Hinweis in Doku | klein | `coding.py`, Doku |
| **P2** | Kategorien-Reihenfolge-Randomisierung als Pilot-Diagnostik | mittel | `prompts.py`, optional |
| **P2** | DSGVO-/Ethik-Hinweise in Onboarding + Doku | klein | M2/M5 |
| **P3** | Repo öffnen, CITATION.cff, Zenodo, PyPI/pyproject.toml, CI, bilinguale README, AI-Entwicklungslog | mittel | ab sofort (JOSS-Uhr) |
| **P3** | CCR-Tool-Paper (≤4.000 Wörter); später pyOpenSci→JOSS; optional Validierungspaper | groß | nach M5 |

Nichts davon erfordert Änderungen am DB-Schema oder an der Grundarchitektur; §4.1–4.4 sind Erweiterungen von `reliability.py`/`reports.py` plus Konfigurationsfelder. Die Architektur trägt.

---

## 8. Zentrale Quellen

Methodische Anforderungen: Törnberg (2024) *Best Practices for Text Annotation with LLMs*, Sociologica 18(2) / arXiv:2402.05129 · Pangakis, Wolken & Fasching (2023) *Automated Annotation with Generative AI Requires Validation*, arXiv:2306.00176 · Gilardi, Alizadeh & Kubli (2023), PNAS 120(30) · Ziems et al. (2024), Computational Linguistics 50(1) · Gielens, Sowula & Leifeld (2025), Journal of Social Policy · Egami et al. (2023) *Design-based Supervised Learning*, NeurIPS / arXiv:2306.04746.

Kritik/Fallstricke: Kim, Garg, Peng & Garg (2025) *Correlated Errors in LLMs*, ICML / arXiv:2506.07962 · Baumann et al. (2025) *LLM Hacking*, arXiv:2509.08825 · Barrie, Palmer & Spirling (2026) *Replication for LLMs* (Draft, arthurspirling.org) · Chen, Zaharia & Zou (2023), arXiv:2307.09009 · Reiss (2023), arXiv:2304.11085 · Ollion et al. (2024), Nature Machine Intelligence 6 · Spirling (2023), Nature 616 · Palmer, Smith & Spirling (2024), Nature Computational Science · Heseltine & Clemm von Hohenberg (2024), Research & Politics · Kristensen-McLachlan et al. (2025), PNAS Nexus 4(4) · Boelaert et al. (2025), Sociological Methods & Research.

Reporting-Standards: Feuerriegel et al. (2026) *GUIDE-LLM*, Nature Human Behaviour (llm-checklist.com) · ODISSEI/Utrecht (2026) *Methodological Guide … Reproducible Text Annotation*, arXiv:2604.09638 · Camuffo et al. (2026) *Variance-Aware LLM Annotation*, arXiv:2601.02370 · Carlson & Burbano (2026), Strategic Management Journal 47(3) · Abdurahman et al. (2025), AMPPS 8(2) · Marzi, Balzano & Marchiori (2024) *K-Alpha Calculator*, MethodsX 12 · Krippendorff (2019) *Content Analysis*, 4. Aufl. · Lacy et al. (2015), J&MC Quarterly 92(4) · EDPB (2025) *AI Privacy Risks & Mitigations – LLMs*.

Tools: quallmer (github.com/quallmer/quallmer, CRAN) · gpt_annotate (github.com/npangakis/gpt_annotate) · LLMCode (github.com/PerttuHamalainen/LLMCode, arXiv:2504.16671) · promptr, rollama, ellmer, tidyllm (CRAN) · POTATO, Label Studio, Prodigy/spacy-llm · QualiGPT (arXiv:2310.07061) · ChatQDA (CHI 2026 EA) · OpenQDA (Uni Bremen) · MAXQDA AI Assist/Tailwind, ATLAS.ti, NVivo.

Publikation: JOSS Submission/Review-Kriterien inkl. Pre-Review-Screening & AI-Policy (joss.readthedocs.io; blog.joss.theoj.org 2026) · pyOpenSci (pyopensci.org, JOSS-Partnerschaft) · CCR Submissions (journal.computationalcommunication.org) · Zenodo-GitHub-Archivierung (help.zenodo.org) · CITATION.cff (citation-file-format.github.io) · FORCE11 Software Citation Principles.

Verifikationsnotiz: Die acht tragenden Claims (JOSS-Gates, quallmer-Existenz/Features, Kim et al. 60 %, Baumann et al. 31 %, Pangakis 250–1.250/≥2 Experten, CCR-Konditionen, Barrie et al. Temp-0-Befund, Krippendorff-Schwellen) wurden am 2026-07-05 gegen die Primärquellen geprüft; alle bestätigt. Einzige offene Angabe: der Publikationsstatus von Barrie/Palmer/Spirling („conditionally accepted", AJPS) ließ sich nicht aus Primärquellen bestätigen — im Paper als Draft zitieren.
