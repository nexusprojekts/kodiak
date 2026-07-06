# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-07-06

First public release. The 0.1.0 line bundles the milestones M1–M5 of the initial
development cycle.

### Added

- **M1 — Core pipeline (no UI).** SQLite storage layer (`kodiak/db.py`) with the
  UNIQUE-constraint resume mechanism, pydantic-validated `config.yaml` /
  `codebuch.yaml` (`kodiak/config.py`), the `generic_csv` importer, segmentation,
  multi-model LLM coding with per-answer validation (JSON schema, allowed values,
  normalized verbatim quote match), Krippendorff's alpha, dataset export, and the
  `kodiak` CLI (`import | segment | code | analyze`).
- **M2 — Streamlit UI and internationalization.** Onboarding wizard, dashboard,
  and connection tests; full i18n catalog with English as the default and
  reference language and German maintained in parallel (`sprache: en|de` plus an
  in-app switcher).
- **M3 — Blind coding, reports, pilot mode.** Card-based blind-coding UI, fully
  self-contained HTML reports (document view + reliability report), pilot mode
  with an order-effect test, precision/recall/F1 and a confusion matrix per
  category, `stichprobe_min_n`, and a notes table.
- **M4 — Reference-project features.** `bundestag_opendata` importer, two-stage
  relevance filter with mandatory blind validation (`stratum=gefiltert`) and
  Wilson-interval false-negative estimation, time-series aggregation
  (`zeitreihe.csv`), an extended methods report (`methodenbericht.md`), and
  reproducibility logging (seed, Ollama digest/quantization, full run archival
  under `ergebnisse/log/`).
- **M5 — Importers, exports, stability, packaging.** `txt_folder` and
  `docx_folder` importers; Apache Parquet exports alongside the CSVs
  (`datensatz.parquet`, `datensatz_wide.parquet`, `zeitreihe.parquet`); a CLI
  pre-run cost preview for `code`; the optional prompt-stability module
  (diagnostic inter-prompt reliability, `kodiak stability`); a bilingual README
  and method documentation; and packaging for distribution (`pyproject.toml`,
  pinned dependencies, `CITATION.cff`, GitHub Actions CI, contributor guidelines).

### Fixed

Pre-release code audit 2026-07-06 (see `docs/dev/AUDIT_2026-07-06.md` for the
full report): 18 bug fixes and 8 closed test-coverage gaps, among them:

- UI project switching no longer leaks the previous project's form state into
  (or silently saves it over) the newly opened project's `config.yaml`, and the
  language switcher no longer rewrites `config.sprache` on open/switch.
- `kodiak init` from an installed wheel now scaffolds a usable project: the
  starter `config.yaml`/`codebuch.yaml` ship inside the package
  (`kodiak/examples/`).
- `datensatz_wide`'s `konsens__<var>` columns are computed over LLM coders only,
  matching the time-series consensus and plan §8.7.
- The dissent stratum of the review sample and the dashboard's human-progress
  count resolve the active codebook's prompt version (never a stability
  paraphrase or permuted pilot version).
- `seed: null` survives a config save/reload instead of reverting to 42; the
  runtime `kostenlimit_eur` stop stays active when a provider omits token usage
  (characters/4 estimate); the stability cost preview counts on-disk paraphrase
  variants.
- Config validation rejects out-of-range `stichprobe_prozent` and an empty
  codebook variable list; folder importers reject calendar-invalid dates,
  report malformed metadata CSVs as localized errors, and strip a leading
  UTF-8 BOM; document-report highlighting works for variable names containing
  spaces; a review comment saved before any coding now warns instead of being
  silently dropped; `analyze` warns when no human codings exist and lists
  `zeitreihe.parquet` among its outputs.

[0.1.0]: https://github.com/nexusprojekts/kodiak/releases/tag/v0.1.0
