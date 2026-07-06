# AI development disclosure log

This file documents how AI tools were used to develop kodiak. It exists because
kodiak is intended for publication (e.g. JOSS), whose submission process requires
an honest, contemporaneous disclosure of AI usage that cannot be reconstructed
after the fact (see `docs/PUBLIKATIONSPLAN.md`, item 0.9).

**Summary.** kodiak was developed in [Claude Code](https://claude.com/claude-code)
using Anthropic's Claude models, with a human owner in the lead. The work was
organized as an orchestrator model that planned and coordinated, plus
implementation subagents that carried out individual work packages. AI produced
architecture drafts (against the human-approved plan in `docs/PROJEKTPLAN.md`),
implementation code, tests, and documentation. The human owner wrote and
approved the plan and the design/decision documents, reviewed the results, and
made all methodological decisions (recorded in `docs/dev/ENTSCHEIDUNGEN.md`).

**How AI output was verified.** Every milestone was gated on:

- the `pytest` suite passing (unit and integration tests, including
  deterministic end-to-end runs with a mock LLM so results are reproducible
  without network access);
- Krippendorff's-alpha implementation checked against published reference
  values;
- owner review of the plan, the interface contracts, and the recorded
  decisions.

No AI-generated content was accepted without passing these checks. Example data
and fixtures are fictional by policy — no real personal data and no real quotes
from real people (`CLAUDE.md`, "Niemals").

## Per-milestone entries

### M1 — Core pipeline without UI (2026-07-02)

AI implemented the storage layer, pydantic config validation, the `generic_csv`
importer, segmentation, multi-model coding with per-answer validation (JSON
schema, allowed values, normalized verbatim quote match), Krippendorff's alpha,
dataset export, and the CLI, following the human-approved plan. Verified via the
pytest suite and a full mock-LLM run over `examples/` producing `datensatz.csv`
and an alpha value; alpha checked against reference values.

### M2 — Streamlit UI and i18n (2026-07-05)

AI implemented the onboarding wizard, dashboard, connection tests, and the
internationalization infrastructure (English default/reference language, German
maintained in parallel), and migrated the M1 strings into the catalog. Verified
via the pytest suite (including i18n placeholder-parity tests) and a headless UI
boot check.

### M3 — Blind coding, reports, pilot mode (2026-07-06)

AI implemented the card-based blind-coding UI, self-contained HTML reports, pilot
mode with an order-effect test, precision/recall/F1 and confusion matrix per
category, `stichprobe_min_n`, and a notes table. Methodological framing
(reportable vs. diagnostic values; human×LLM as the primary metric) was decided
by the owner and recorded in `docs/dev/ENTSCHEIDUNGEN.md`. Verified via the
pytest suite with hand-computed P/R/F1 and confusion-matrix cases.

### M4 — Reference-project features (2026-07-06)

AI implemented the `bundestag_opendata` importer (stdlib XML, fictional
fixtures), the two-stage relevance filter with mandatory blind validation and
Wilson-interval false-negative estimation, time-series aggregation, the extended
methods report, and reproducibility logging (seed, Ollama digest/quantization,
full run archival). Verified via the pytest suite and a CLI end-to-end run on
`examples/` with a mock LLM, including the reliability and methods reports.

### M5 — Importers, exports, stability, packaging (2026-07-06)

AI implemented the `txt_folder`/`docx_folder` importers, Parquet exports, the CLI
pre-run cost preview, the optional prompt-stability module (diagnostic
inter-prompt reliability), the bilingual README and method documentation, and the
packaging/publication scaffolding (`pyproject.toml`, pinned dependencies,
`CITATION.cff`, GitHub Actions CI, contributor guidelines, this log). Verified via
the pytest suite, a CLI end-to-end mock run including the stability module and
Parquet outputs, a headless UI boot check, and a build of the distribution
artifacts.
