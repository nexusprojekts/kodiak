# Methodik

*English version → [methode.md](methode.md)*

Diese Seite erklärt, was kodiak methodisch leistet und was nicht, wie die Reliabilitätswerte zu lesen sind, welche verbindlichen Regeln diese Werte belastbar machen, welche Limitationen gelten und wie das Tool zu zitieren ist. Sie ist zum einmaligen Lesen gedacht, bevor du Ergebnisse berichtest.

---

## Verbindliche Regeln (bereits gültig, unabhängig vom Ausbaustand dieser Seite)

- **Blindheits-Regel:** Wer die Modell-Labels eines Segments gesehen hat (Dokumentreports, Dissens-Ansicht, Exporte), codiert dieses Segment nicht mehr blind. Solche Codierungen fließen nicht in berichtbare Reliabilitätswerte ein. Die UI warnt beim Wechsel von Report-Ansichten zur Blindcodierung; über Sitzungen hinweg ist die Regel technisch nicht erzwingbar und liegt in der Verantwortung des Teams (Plan §8.6).
- **Kennzahlen-Hierarchie:** Mensch×LLM-Alpha auf der Zufallsstichprobe ist die primäre berichtbare Kennzahl. LLM×LLM-Übereinstimmung heißt „Konsistenz zwischen Modellen" und ist kein Validitätsnachweis (korrelierte Fehler zwischen LLMs; `docs/BELASTBARKEITS_REVIEW.md` §3).

Diese beiden Regeln sind normativ. Der Rest dieser Seite führt sie und die daraus folgenden Berichtspflichten aus.

---

## Was kodiak methodisch tut — und was nicht

**kodiak tut:**

- aus einem Korpus eine dokumentierte, reproduzierbare Codierung machen: mehrere Modelle codieren jedes Segment nach einem Codebuch, jede Codierung wird gegen eine wörtliche Belegstelle geprüft, und alles (Rohantworten, Config- und Codebuch-Snapshots, Prompt-Versionen) wird archiviert, sodass jede Zahl bis zur API-Antwort rückverfolgbar ist;
- die **Reliabilität** gegen eine menschliche Zufallsstichprobe schätzen (Krippendorff's Alpha mit Bootstrap-Konfidenzintervall, pro Variable und pro Modell), dazu Konfusionsmatrix und Precision/Recall/F1 pro Kategorie;
- die berichtbare Auswertung (Zufallsstichprobe) strikt von diagnostischen Auswertungen (Dissens-Fälle, Prompt-Stabilität, Reihenfolge-Effekte) trennen;
- einen Datensatz (long und wide, CSV und Parquet) und einen automatisch erzeugten Methodenbericht liefern, der direkt als Grundlage eines Methodenkapitels oder Anhangs dient.

**kodiak tut nicht:**

- irgendeine nachgelagerte statistische Inferenz (Regression, Hypothesentests, Effektschätzung). Das ist ein bewusstes Nichtziel. LLM-Labels, die direkt in nachgelagerte Modelle einfließen, erzeugen selbst bei hoher Accuracy verzerrte Schätzungen (Egami et al. 2023); substanzielle Schlüsse bleiben dir überlassen, mit den unter [Limitationen](#limitationen) genannten Korrekturverfahren;
- menschliches Urteil ersetzen. Es misst, wie gut Modelle *dein* Codebuch auf *deinem* Material reproduzieren; ob das Codebuch selbst valide ist, kann es nicht sagen;
- Übereinstimmung zwischen Modellen als Ersatz für die Validierung gegen Menschen behandeln (siehe unten).

---

## Krippendorff's Alpha interpretieren

Alpha ist ein zufallskorrigiertes Übereinstimmungsmaß: 1 bedeutet perfekte Übereinstimmung, 0 bedeutet Übereinstimmung nicht besser als Zufall, und es kann negativ werden, wenn die Uneinigkeit systematisch ist. kodiak berechnet es auf dem vom Variablentyp vorgegebenen Messniveau (nominal oder ordinal), mit einem Bootstrap-95%-Konfidenzintervall und Prozent-Übereinstimmung als Zweitmaß.

Die üblichen Richtwerte (Krippendorff 2019; kodifiziert in Marzi, Balzano & Marchiori 2024):

| Alpha | Übliche Lesart |
|---|---|
| ≥ 0,800 | belastbar genug, um darauf Schlüsse zu stützen |
| 0,667 – 0,800 | nur für vorsichtige, klar eingeschränkte Schlüsse |
| < 0,667 | nicht als Grundlage für Schlüsse nutzbar |

**Lies diese Schwellen mit Krippendorffs eigenen Vorbehalten — es sind Konventionen, keine Gesetze:**

- Alpha hängt von der **Randverteilung** ab. Bei schiefen Kategorien (eine seltene Kategorie wird fast nie vergeben) kann ein hohes Alpha verbergen, dass genau diese seltene Kategorie miserabel codiert wird; umgekehrt kann die Übereinstimmung schlecht aussehen, wenn es schlicht wenig Varianz gibt, über die man übereinstimmen könnte. Lies Alpha immer **zusammen mit** der von kodiak berichteten Precision/Recall/F1 pro Kategorie und der Konfusionsmatrix — eine gute Median-Accuracy verdeckt regelmäßig Kategorien mit Precision oder Recall unter 0,5 (Pangakis, Wolken & Fasching 2023).
- Alpha hängt von der **Zahl der Kategorien** und vom **Stichprobenumfang** ab (daher das Konfidenzintervall — berichte es, nicht nur den Punktschätzer).
- Eine einzelne Schwelle darf nie mechanisch angewendet werden. Berichte Alpha, sein KI, das n, das Messniveau und die Kategorien-Metriken und überlasse das Urteil den Lesenden.
- Das berichtbare Alpha ist das auf der **Zufallsstichprobe allein**. Der Wert inklusive Dissens-Fällen ist diagnostisch und wird getrennt ausgewiesen; berichte ihn nie als Reliabilität der Daten.

---

## Berichtbar vs. diagnostisch

kodiak erzwingt eine Trennung, die für ehrliches Berichten zentral ist:

- **Berichtbar:** Reliabilitätswerte auf der **Zufallsstichprobe** (bzw. geschichteten Zufallsstichprobe mit bekannten Ziehungswahrscheinlichkeiten). Nur Zufallsstichproben liefern berichtbare Reliabilität (Krippendorff 2019; Lacy et al. 2015).
- **Diagnostisch (nie als Reliabilität berichten):** das Dissens-Stratum (bewusst nicht zufällig — es übergewichtet schwierige Fälle), das Prompt-Stabilitätsmodul und der Pilot-Reihenfolge-Test. Sie helfen, das Codebuch zu verbessern und Probleme zu erkennen; sie sind kein Nachweis über die Qualität der Enddaten.

---

## Mensch × LLM ist primär; LLM × LLM ist nur „Konsistenz zwischen Modellen"

Die wichtigste Interpretationsregel. Es ist verlockend, mehrere LLMs als unabhängige Coder zu behandeln und ein hohes Alpha zwischen ihnen als Reliabilität zu lesen. **Tu das nicht.** LLMs machen **korrelierte** Fehler: auf überlappenden Daten trainiert, stimmen sie auch darin überein, *was* sie falsch codieren, und diese Fehlerkorrelation ist bei großen, akkuraten Modellen *höher*, selbst über Anbieter hinweg (Kim, Garg, Peng & Garg 2025). Menschliche Coder sind annähernd unabhängige Messinstrumente; Frontier-LLMs sind es nicht. Ein hohes Alpha zwischen drei Modellen kann schlicht bedeuten, dass alle drei denselben Bias teilen.

Konsequenzen, durchgängig in kodiaks Reports und dieser Doku umgesetzt:

- Die **primäre berichtbare Kennzahl ist Mensch×LLM-Alpha** auf der Zufallsstichprobe (gesamt und je Modell). Das Konsenslabel (Modalwert/Median über die Modelle) ist eine abgeleitete Komfortspalte, kein validierter Wert — bei korrelierten Fehlern verstärkt es geteilten Bias, statt ihn auszumitteln.
- LLM×LLM-Alpha wird stets als **„Konsistenz zwischen Modellen"** bezeichnet, nie als „Reliabilität" im validierenden Sinn.
- `analyze` **warnt, wenn keine Human-Codings vorliegen**: ohne menschliches Gegensample ist keine Validitätsaussage möglich.
- Modellvielfalt bleibt sinnvoll — als **Robustheitscheck** (Divergenz zwischen Modellen ist ein Warnsignal) und zur Identifikation von Dissens-Fällen für die menschliche Prüfung. Nur die Beweislast-Rhetorik muss stimmen.

Praktisch heißt das: Codiere immer eine menschliche Zufallsstichprobe mit **demselben Codebuch**, blind, idealerweise von mindestens zwei Fachexpert:innen (das erlaubt zugleich ein Mensch×Mensch-Alpha als Benchmark — der beste verfügbare Maßstab dafür, was auf dem Material erreichbar ist).

---

## Relevanzfilter: verpflichtende False-Negative-Schätzung

Bei sehr großen Korpora entscheidet der optionale zweistufige Relevanzfilter, welche Segmente überhaupt codiert werden. Das macht ihn zu einem potenziellen blinden Fleck: eine KI entschiede unbeobachtet, welche Stellen nie gesehen werden. kodiak macht daher eine menschliche Kontrolle **verpflichtend**, sobald der Filter aktiv ist:

- Ein Zufallssample der **verworfenen** Segmente (Stratum `gefiltert`) kommt in die Prüfliste, und menschliche Coder beurteilen deren Relevanz **blind** (jede Prüfkarte beginnt mit der Relevanzfrage, vor allen Kategorien);
- aus diesen Urteilen schätzt `analyze` die **False-Negative-Quote** des Filters (Segment-Mehrheit, mit Wilson-95%-Konfidenzintervall) und weist sie im Reliabilitäts- und im Methodenbericht aus.

Ist die False-Negative-Schätzung hoch, verwirft der Filter relevantes Material und seine Schlagwort-/LLM-Kriterien müssen gelockert werden. Berichte diesen Wert neben der Behaltensquote des Filters; der Anteil relevanter Segmente pro Zeiteinheit („Salienz") kann selbst eine inhaltliche Kennzahl sein.

---

## Prompt-Stabilitätsmodul (diagnostisch)

Mit einer Handvoll Prompt-Paraphrasen lässt sich „praktisch alles als statistisch signifikant darstellen" (das „LLM-Hacking"-Risiko; Baumann et al. 2025). Das optionale Modul `kodiak stability` setzt Prompt Stability Scoring um (Barrie, Palaiologou & Törnberg 2024): Es paraphrasiert **nur das System-Prompt-Gerüst** — Codebuch-Definitionen, Kategorien, Abgrenzungsregeln und Ankerbeispiele bleiben **wörtlich** —, codiert ein Zufalls-Subsample mit jeder Paraphrase je aktivem Modell und berechnet Krippendorff's Alpha *über die Paraphrasen* (Inter-Prompt-Reliabilität).

Dieser Wert ist **rein diagnostisch**. Er sagt dir, wie empfindlich deine Ergebnisse gegenüber der zufälligen Formulierung des Prompts sind; er ist **kein** Nachweis von Validität oder der Reliabilität der codierten Daten und nie Teil des Standard-Workflows. Ein niedriges Inter-Prompt-Alpha ist ein Warnsignal, dass deine Befunde an der Prompt-Formulierung hängen könnten. Gegen selektives Berichten listet der Methodenbericht **alle** je genutzten Prompt-Versionen (mit Hashes und Zeitstempeln), nicht nur die finale — das wirksamste Gegenmittel gegen den Verdacht des Prompt-Fishings (analog zu p-Hacking).

---

## Limitationen

Benenne diese in jeder Ausarbeitung ehrlich; kodiaks Methodenbericht enthält einen Limitationen-Baustein, der sie abdeckt.

- **Nicht-Determinismus selbst bei Temperature 0.** Temperature 0 macht proprietäre API-Modelle **nicht** deterministisch — identische Läufe können unvorhersehbar korrelieren (Barrie, Palmer & Spirling 2026). Offene, lokal laufende Modelle replizieren bei Temperature 0 praktisch perfekt. Für publikationskritische Arbeit sind offene, lokal versionierte Modelle vorzuziehen (Ollama oder ein Uni-Host), samt eines mitvalidierten Open-Weight-Backup-Modells. Deshalb unterstützt kodiak auch Wiederholungsläufe (`k > 1`) als Intra-Coder-Konsistenzmaß.
- **Korrelierte Fehler zwischen LLMs** (Kim et al. 2025) — siehe den Abschnitt oben. Hohe Übereinstimmung zwischen Modellen ist keine Validität.
- **Trainingsdaten-Kontamination.** Öffentliche Korpora (etwa Bundestagsprotokolle) sind mit an Sicherheit grenzender Wahrscheinlichkeit in den Trainingsdaten aller großen Modelle, möglicherweise auch publizierte menschliche Codierungen ähnlicher Korpora. Wo möglich, validiere Korpusteile von vor und nach dem Trainings-Cutoff eines Modells getrennt (Törnberg 2024).
- **Downstream-Bias.** LLM-Labels direkt in Regressionen zu verwenden erzeugt selbst bei 80–90 % Accuracy substanziellen Bias — die Überdeckung eines 95%-KI fiel beobachtet auf ~40 % (Egami et al. 2023). kodiak macht bewusst keine nachgelagerte Statistik; führst du sie durch, nutze ein Korrekturverfahren wie Design-based Supervised Learning (DSL). Praktisch: kodiaks Zufallsstichprobe mit **bekannten Ziehungswahrscheinlichkeiten** plus die exportierten Human-Labels sind genau die Inputs, die DSL braucht („DSL-ready"-Export).
- **Modell-Deprecation.** API-Modelle werden still aktualisiert oder abgeschaltet; das Verhalten eines Modells kann sich binnen Monaten deutlich ändern (Chen, Zaharia & Zou 2023). Halte die exakte Modellversion und das Abrufdatum fest (kodiak tut das) und bevorzuge versionierte offene Modelle für alles, was du später reproduzieren musst.
- **Sprache und Länge.** Die Genauigkeit sinkt tendenziell bei längeren Texten und leicht bei nicht-englischen Texten (Heseltine & Clemm von Hohenberg 2024). Sieh dir die Segmentlängen-Verteilung an (im Methodenbericht) und validiere ggf. nach Subgruppen (Zeitraum, Segmentlänge).

**Empfehlungen.** Für publikationskritische Läufe offene, lokal laufende, exakt versionierte Modelle bevorzugen; ein validiertes Backup-Modell bereithalten. Codebuch und Prompt vorab registrieren (z. B. auf OSF) — der Pilot-Workflow legt das Einfrieren vor der Feldphase ohnehin nahe. Bei personenbezogenen oder sensiblen Daten keine Texte ohne Rechtsgrundlage an Dritt-APIs senden (DSGVO; EDPB-Guidance 2025); lokale Modelle sind die datenschutzfreundliche Alternative, und der Methodenbericht dokumentiert, welche Daten an welchen Anbieter gingen.

---

## Zitieren

Wenn du kodiak nutzt, zitiere es bitte. Das Repository liefert eine maschinenlesbare [`CITATION.cff`](../CITATION.cff); auf GitHub erzeugt der Knopf *„Cite this repository"* daraus einen BibTeX- oder APA-Eintrag. Ein zitierbarer Zenodo-DOI kommt nach dem ersten archivierten Release hinzu. Vorschlag:

> Schmidt, N., & Diehl, Y. (2026). *kodiak: LLM-assisted qualitative mass content analysis with reliability control* (Version 0.1.0) [Computer software]. https://github.com/nexusprojekts/kodiak

Zitiere außerdem die primären methodischen Quellen, auf denen deine konkrete Analyse beruht (etwa Krippendorff 2019 für Alpha; Barrie, Palaiologou & Törnberg 2024, wenn du Prompt-Stabilität berichtest).

---

## Quellen

Törnberg (2024) *Best Practices for Text Annotation with LLMs*, Sociologica 18(2) / arXiv:2402.05129 · Pangakis, Wolken & Fasching (2023) *Automated Annotation with Generative AI Requires Validation*, arXiv:2306.00176 · Krippendorff (2019) *Content Analysis*, 4. Aufl. · Lacy, Watson, Riffe & Lovejoy (2015), Journalism & Mass Communication Quarterly 92(4) · Marzi, Balzano & Marchiori (2024) *K-Alpha Calculator*, MethodsX 12 · Kim, Garg, Peng & Garg (2025) *Correlated Errors in LLMs*, ICML / arXiv:2506.07962 · Baumann et al. (2025) *LLM Hacking*, arXiv:2509.08825 · Barrie, Palaiologou & Törnberg (2024) *Prompt Stability Scoring* · Barrie, Palmer & Spirling (2026) *Replication for LLMs* (Draft) · Chen, Zaharia & Zou (2023), arXiv:2307.09009 · Egami, Hinck, Stewart & Wei (2023) *Design-based Supervised Learning*, NeurIPS / arXiv:2306.04746 · Heseltine & Clemm von Hohenberg (2024), Research & Politics · EDPB (2025) *AI Privacy Risks & Mitigations – LLMs*.

Eine ausführlichere Aufarbeitung des Forschungsstands hinter diesen Entscheidungen steht in [`BELASTBARKEITS_REVIEW.md`](BELASTBARKEITS_REVIEW.md).
