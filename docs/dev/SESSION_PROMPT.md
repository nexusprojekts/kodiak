# Session-Prompt-Vorlage für kontextlose Weiterarbeit

Alles zwischen den Trennlinien kopieren, `<NUMMER>` ersetzen (optional die Paket-Zeile ausfüllen oder löschen), als erste Nachricht in einer frischen Session senden. Modell der Session: **Fable** (Orchestrator). Die Vorlage erzwingt, dass Implementierung an Opus-Subagents delegiert wird.

---

ultracode

Co

---

## Hinweise zur Verwendung

- **Ein Milestone pro Session.** Bei sehr großen Milestones (M2, M3) lieber zweimal starten: erst „nur Contract + Welle 0/1", dann „Rest laut Contract" — die Vorlage deckt beides über die optionale Paket-Zeile ab.
- Die Vorlage setzt voraus, dass `CLAUDE.md` gepflegt ist — sie ist das einzige Gedächtnis zwischen Sessions. Abschlussschritt 5 ist deshalb nicht optional.
- Reihenfolge der Milestones: M2 → M3 → M4 → M5 (Abhängigkeiten: M3 braucht die UI-Basis aus M2; M4-Methodenbericht braucht M3-Metriken; M5 härtet alles).
