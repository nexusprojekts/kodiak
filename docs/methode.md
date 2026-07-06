# Methodik (Entwurf)

## Verbindliche Regeln (bereits gültig, unabhängig vom Ausbaustand dieser Seite)

- **Blindheits-Regel:** Wer die Modell-Labels eines Segments gesehen hat (Dokumentreports, Dissens-Ansicht, Exporte), codiert dieses Segment nicht mehr blind. Solche Codierungen fließen nicht in berichtbare Reliabilitätswerte ein. Die UI warnt beim Wechsel von Report-Ansichten zur Blindcodierung; über Sitzungen hinweg ist die Regel technisch nicht erzwingbar und liegt in der Verantwortung des Teams (Plan §8.6).
- **Kennzahlen-Hierarchie:** Mensch×LLM-Alpha auf der Zufallsstichprobe ist die primäre berichtbare Kennzahl. LLM×LLM-Übereinstimmung heißt „Konsistenz zwischen Modellen" und ist kein Validitätsnachweis (korrelierte Fehler zwischen LLMs; `docs/BELASTBARKEITS_REVIEW.md` §3).

## TODO (M4/M5), siehe Plan §12

- Was kodiak methodisch tut und was nicht
- Interpretation von Krippendorff's Alpha (Richtwerte α ≥ .80 belastbar, .67–.80 vorsichtig, < .67 unbrauchbar; CI)
- Berichtbare vs. diagnostische Reliabilitätswerte
- Konfusionsmatrix und Precision/Recall/F1 pro Kategorie lesen
- Limitationen (Nicht-Determinismus, korrelierte Fehler, Modell-Bias, Trainingsdaten-Kontamination, Downstream-Bias/DSL)
- Empfehlung Open-Weight-Modelle + Backup-Modell; Datenschutz bei API-Nutzung
- Zitiervorschlag
