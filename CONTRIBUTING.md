# Contributing to kodiak

Thanks for your interest in improving kodiak. This guide covers the development
setup, the conventions the codebase enforces, and how to get a change reviewed.

Before you start, please read the two authoritative documents:

- [`docs/PROJEKTPLAN.md`](docs/PROJEKTPLAN.md) — architecture, data model, config
  formats, workflow details, edge cases, and acceptance criteria. In case of a
  conflict between code and plan, the plan wins (unless a deviation is recorded
  in [`docs/dev/ENTSCHEIDUNGEN.md`](docs/dev/ENTSCHEIDUNGEN.md)).
- [`CLAUDE.md`](CLAUDE.md) — the working conventions summarized below.

By participating you agree to abide by our
[Code of Conduct](CODE_OF_CONDUCT.md).

## Development setup

kodiak targets **Python ≥ 3.11**. Use a virtual environment.

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Windows (PowerShell)
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Run the tool:

```bash
python -m kodiak.cli --help    # CLI: import | segment | filter | code | pilot | review | analyze | stability
streamlit run app.py           # Streamlit UI
```

## Running the tests

The full test suite must be green before a change is merged:

```bash
./.venv/bin/python -m pytest          # macOS / Linux
.venv\Scripts\python -m pytest        # Windows
```

CI runs the same suite on Ubuntu and Windows against Python 3.11 and 3.12.
Please add tests for any new behavior; put them in the test file that matches the
module you touched, or in a new `tests/test_<feature>.py`.

## Conventions (must-follow)

These rules are non-negotiable — they keep the tool method-safe and portable:

- **User-facing text only via i18n.** Every string shown in the UI, CLI, or
  reports goes through the catalog in [`kodiak/i18n.py`](kodiak/i18n.py) as
  `t("some.key")`. **English** is the default and reference language; **German**
  is maintained in full. Never inline user-facing strings. Placeholders must be
  identical in both languages (the i18n tests enforce parity).
- **Code, comments, docstrings, and commit messages are in English.** YAML config
  keys stay German (they are part of the v1 config contract).
- **Paths only via `pathlib`.** Windows compatibility is mandatory — no `os.path`
  string joins, no hard-coded separators.
- **Nothing project-specific hardcoded.** No scales, categories, party names, or
  date assumptions in code — everything comes from the config.
- **Configs go through pydantic.** `config.yaml` and `codebuch.yaml` are always
  validated by the models in [`kodiak/config.py`](kodiak/config.py); never pass
  raw YAML through.
- **The DB schema is owned by [`kodiak/db.py`](kodiak/db.py).** The UNIQUE
  constraint on `codings` is the resume mechanism — do not remove it. Any schema
  change needs a migration note in `docs/dev/ENTSCHEIDUNGEN.md`.
- **Every LLM answer is validated** (JSON schema, allowed values, normalized
  verbatim quote match); invalid codings get `valid=false` and never enter the
  analysis.
- **Never commit** `.env`, `projekte/`, real API keys, or example data containing
  real personal data or real quotes from real people.

## Adding an importer

Importers are self-registering. To add one (e.g. `my_source`):

1. Create `kodiak/importers/my_source.py` with a class decorated by
   `@register_importer("my_source")` that implements
   `load(self, params: dict, *, project_dir: Path) -> Iterator[Document]`.
   `Document` (`source_id, title, date, text, meta`) comes from
   `kodiak.importers.base`; `date` is an ISO `YYYY-MM-DD` string or `None`.
2. Import your module in
   [`kodiak/importers/__init__.py`](kodiak/importers/__init__.py) so the
   `@register_importer` decorator runs at package import time.
3. Raise `ImportFehler` (with a `t(...)` message) for any read/parse problem;
   add the needed keys to `kodiak/i18n.py` (EN + DE).
4. Add `tests/test_my_source.py` with fictional fixtures only — never real
   personal data or real quotes.

No other code needs to change: the wizard and CLI discover importers through
`available_importers()`.

## Pull request flow

1. Open an issue first for anything non-trivial (use the bug-report or
   feature-request template) so the design can be discussed.
2. Branch off `main`, keep commits focused, and write English commit messages.
3. Make sure `pytest` is green locally and that any new user-facing text exists
   in both English and German.
4. Open a PR describing what changed and why; link the issue. A maintainer will
   review it.

Questions are welcome via issues. Thank you for contributing!
