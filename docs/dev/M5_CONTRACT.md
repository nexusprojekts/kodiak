# kodiak — Milestone M5 Implementation Design

Authoritative source: `docs/PROJEKTPLAN.md` (§8.1 importers, §8.4 cost, §8.8 outputs, §8.9 stability, §11 tests, §12 docs, §13.5 scope, §15 acceptance) and `docs/PUBLIKATIONSPLAN.md` (Phase 0). Conventions: `CLAUDE.md` + `docs/dev/M1_CONTRACT.md` §0/§6 (frozen signatures; all M5 changes to existing functions are **additive keyword params with defaults**). All code/identifiers/docstrings/commits in English; **all user-facing strings via `kodiak/i18n.py`** (EN reference + DE complete). `pathlib` only. Pydantic v2.

Absolute repo root: `/Users/noah/Documents/Claude Code access/kodiak`. Python env: **use `.venv` (Python 3.11.15)** — system python3 is 3.9. Run tests as `./.venv/bin/python -m pytest`.

**M5 scope after recon** (already done in M1–M4, do NOT rebuild): cost-estimation core (`coding.estimate_cost`, price fields `ModellConfig.preis_prompt_eur_pro_1k`/`preis_completion_eur_pro_1k`, runtime stop at `codierung.kostenlimit_eur` → status `stopped`, wizard step-7 + dashboard display), LICENSE (MIT), `.env.example`, `docs/assets/workflow.svg`, i18n infrastructure. Remaining M5 work is exactly the work packages below.

---

## 0. Cross-cutting rules for every M5 agent

1. Frozen signatures from `M1_CONTRACT.md` §1/§6 may only be extended by **appending keyword-only params with defaults** that preserve old behavior.
2. New user-facing text: **only** via `t("<key>")` — the keys are pre-registered in `kodiak/i18n.py` by the i18n work package (WP-I) with texts fixed in §7 of this document. If a key you need is missing, add it following §7's style (EN + DE, same placeholders both languages) — do not inline strings.
3. `t()` always runs `str.format(**params)`: catalog values that show literal braces (e.g. the placeholder names `{kontext}`) must double them (`{{kontext}}`).
4. Errors: raise `KodiakError` subclasses with `t(...)` messages. Importer errors: `ImportFehler` (`kodiak/importers/base.py:19`).
5. DB schema: **no changes** in M5 (no new tables/columns). Anything else requires a migration note in `docs/dev/ENTSCHEIDUNGEN.md` — not planned.
6. Dates/times in artifacts use real timestamps (module code may use `datetime.now()`); CSV/JSON conventions as before (UTF-8, decimal point, ISO dates).
7. Each agent owns exactly the files listed for its WP; touch nothing else. Tests live in the WP's own test files.
8. Verify your work: run your own test files plus any test file you touched, with `./.venv/bin/python -m pytest tests/<yours> -q`, before reporting done.

---

## 1. WP-A — `txt_folder` + `docx_folder` importers (plan §8.1)

**Owns:** `kodiak/importers/txt_folder.py`, `kodiak/importers/docx_folder.py`, `kodiak/importers/folder_utils.py` (new), `kodiak/importers/__init__.py`, `kodiak/ui/forms.py` (only if importer dropdown needs the new names), `tests/test_txt_folder.py`, `tests/test_docx_folder.py`, `tests/fixtures/txt_beispiel/` (small fictional text fixtures — **never real personal data or real quotes**).

Both files currently exist as docstring-only stubs; `__init__.py` deliberately does not import them — add the imports so `@register_importer` runs (pattern: `generic_csv.py:50`).

### Interface (both importers)

```python
@register_importer("txt_folder")
class TxtFolderImporter:
    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]: ...

@register_importer("docx_folder")
class DocxFolderImporter:
    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]: ...
```

`Document` from `base.py:32` (`source_id, title, date, text, meta`). One file = one document.

### Shared params (validated in `folder_utils.py`, reused by both)

| param | type/default | behavior |
|---|---|---|
| `ordner` | str, default `"daten/eingang"` | resolved against `project_dir` if relative; missing dir → `ImportFehler` `error.folder_import.ordner_fehlt` |
| `muster` | str, default `"*.txt"` / `"*.docx"` | `Path.glob`; zero matches → `ImportFehler` `error.folder_import.keine_dateien` |
| `rekursiv` | bool, default `False` | `rglob` when true |
| `datum_regex` | str \| None | applied to filename **stem**; must contain named groups `jahr`, `monat`, `tag`, else `ImportFehler` `error.folder_import.regex_ungueltig` (validate once up front). Non-matching filename → `date=None` (no error). Matched values are zero-padded to `YYYY-MM-DD`. |
| `metadaten_csv` | str \| None | path (relative to `project_dir` if not absolute) to a CSV with required column `dateiname` (relative filename as emitted in `source_id`); optional columns `titel`, `datum` (ISO, invalid → `ImportFehler` `error.folder_import.datum_ungueltig`); all other columns go into `Document.meta`. Missing file → `error.folder_import.metadaten_fehlt`; missing `dateiname` column → `error.folder_import.metadaten_spalte_fehlt`. CSV values take precedence over `datum_regex`/stem-title. |
| `encoding` | str, default `"utf-8"` (**txt only**) | decode failure → `ImportFehler` `error.folder_import.lesefehler` with filename + reason |

Files are yielded in **sorted path order** (deterministic). `source_id` = path relative to `ordner`, POSIX separators. `title` default = filename stem. `meta` always contains `{"dateiname": <source_id>}` plus extra CSV columns.

**docx specifics:** use `python-docx` (already a dependency). Text = non-empty paragraph texts joined with `"\n\n"`. Tables are ignored in v1 (document in module docstring). Unreadable/corrupt file → `ImportFehler` `error.folder_import.lesefehler`.

**forms.py check:** if the wizard step-2 importer selectbox derives options from `available_importers()`, no change; if it hardcodes names/descriptions, add the two importers using i18n keys `ui.wizard.importer_desc_txt_folder` / `ui.wizard.importer_desc_docx_folder` (§7) following the existing pattern.

### Tests

`test_txt_folder.py`: registry lookup via `get_importer("txt_folder")`; basic load from fixture dir (sorted order, source_id/title, `date=None`); `datum_regex` happy path + non-matching stem → None + invalid regex (missing groups) → `ImportFehler`; `metadaten_csv` (titel/datum/extra→meta, precedence over regex, missing file / missing `dateiname` column / bad date → `ImportFehler`); `encoding="latin-1"` fixture created in `tmp_path`; `rekursiv`; missing folder and zero matches → `ImportFehler`. Assert error identity via `t("error.folder_import.…", …) == str(exc)` (EN default, conftest pins language).

`test_docx_folder.py`: build .docx files in `tmp_path` with `python-docx` (no binary fixtures committed); paragraph join + empty-paragraph skip; corrupt file (write garbage bytes as `.docx`) → `ImportFehler`; `metadaten_csv` reuse; registry lookup.

---

## 2. WP-C — Parquet export (plan §8.8) + CLI pre-run cost display (plan §8.4)

**Owns:** `kodiak/export.py`, `kodiak/aggregate.py`, `kodiak/cli.py`, `tests/test_export.py` (additive), `tests/test_aggregate.py` (additive), `tests/test_cli_costs.py` (new). `pyarrow` is added to `requirements.txt` by WP-D (already installed in `.venv`) — just `import pyarrow`-via-pandas (`df.to_parquet(..., engine="pyarrow", index=False)`).

### 2.1 Parquet

- `export_long(...)` and `export_wide(...)` (signatures frozen, `export.py:101/161`) additionally write `datensatz.parquet` / `datensatz_wide.parquet` next to the CSVs (same DataFrame, `index=False`) and **keep returning the CSV path** (frozen return type). 
- `export_all(...)` (`export.py:245`) returns the list extended by the two Parquet paths: `[long_csv, wide_csv, long_parquet, wide_parquet]` (callers just print/display the list — verify `cmd_analyze` and results UI render lists generically; they do).
- `aggregate` (the writer of `zeitreihe.csv`): also write `zeitreihe.parquet` next to it; the existing return/result contract keeps pointing at the CSV. Only when `zeiteinheit != "keine"` (AC#8 untouched).
- No new i18n keys needed.

### 2.2 CLI pre-run cost estimate (`cmd_code`, `cli.py:243`)

Before calling `workflow.run_code`, print via `stdout`:

1. `n_segments` = `db.count_segments_by_relevance()["relevant"]` if `config.relevanzfilter.aktiv` else `db.count_segments()` (mirrors the worklist guard).
2. `costs = coding.estimate_cost(config, codebuch, n_segments)` (`coding.py:1128`).
3. Print `cli.code.cost_header` (with `n_segments`), then per active model either `cli.code.cost_row` (`eur` formatted `"{:.2f}"`) or — when the model has **no prices configured and provider != "mock"** — `cli.code.cost_row_unknown`; then `cli.code.cost_total` (sum of known estimates).
4. If `config.codierung.kostenlimit_eur` is set and the **total estimate** exceeds it and neither `--trotzdem` nor `--mock` was passed (mock runs cost nothing — never abort them): print `cli.code.cost_limit_abort` to **stderr** and return 1 **without starting the run**.

New flag on the `code` subparser: `--trotzdem` (store_true, help `cli.args.trotzdem`). Runtime enforcement in `coding.py` stays untouched (it remains the hard guarantee).

### Tests (`tests/test_cli_costs.py`)

Build a tmp project like `test_ui_dashboard._prepare_project` does (init, copy `examples/` data + codebook, mock models), then via `cli.main([...])` + `capsys`: (a) estimate block printed with mock models (0.00 rows, total 0.00); (b) model with prices → correct arithmetic vs hand-computed `estimate_cost` value; (c) priceless non-mock model → `cost_row_unknown` line; (d) `kostenlimit_eur` set low + priced model → exit 1, abort message on stderr, **no codings in DB**; (e) same + `--trotzdem` → run proceeds (mock forced via `--mock`… note `--mock` coerces provider to mock with 0 cost, so for (d)/(e) assert on the priced-model estimate with `--mock` absent but provider `mock` in config — the estimate is computed from config prices before any provider is constructed; pick the simplest arrangement that never performs a network call: prices on a `provider: "mock"` model still yield 0 — so instead set prices on an `openai_compatible` model and let the abort trigger **before** `run_code` is reached; for (e) use `--trotzdem --mock` so the run itself is mock-forced). Parquet tests: extend `test_export.py` (files exist; `pd.read_parquet` round-trip equals CSV content incl. `None` dates; `export_all` returns 4 paths) and `test_aggregate.py` (`zeitreihe.parquet` written when zeiteinheit=monat; absent when `keine`).

---

## 3. WP-D — Packaging & publication prep (PUBLIKATIONSPLAN Phase 0)

**Owns:** `pyproject.toml`, `CITATION.cff`, `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `.github/**`, `docs/dev/AI_LOG.md`, `requirements.txt`, `.gitignore` (only if needed), **templates move** `templates/` → `kodiak/templates/` incl. the one-line fix in `kodiak/reports.py`, `tests/test_scaffold.py` (path assertions).

1. **Templates into the package** (wheel self-containment): `git mv templates kodiak/templates` (drop `.gitkeep` if now redundant), change `reports.py:31` to `_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"`. Grep the repo for other `templates` path references (tests, docs) and fix those you own; report any you don't own.
2. **`pyproject.toml`** (setuptools): `name = "kodiak-qda"` (PyPI name `kodiak` is squatted; import name stays `kodiak` — decision logged in ENTSCHEIDUNGEN by the orchestrator), `version = "0.1.0"`, `requires-python = ">=3.11"`, `license = "MIT"` + `license-files`, `readme = "README.md"`, authors: Noah Schmidt, Yannick Diehl; description (EN, one sentence, from CLAUDE.md's project summary); keywords + classifiers (Science/Research, Sociology, Text Processing); `dependencies` = the pinned runtime list (mirror requirements.txt minus pytest); `[project.optional-dependencies] dev = ["pytest==…"]`; `[project.scripts] kodiak = "kodiak.cli:main"` (console-script wrapper `sys.exit()`s the returned int); `[project.urls]` → `https://github.com/nexusprojekts/kodiak`; `[tool.setuptools] packages = ["kodiak", "kodiak.importers", "kodiak.ui"]` (or find-directive) + `[tool.setuptools.package-data] kodiak = ["templates/*.j2"]`. Validate: `./.venv/bin/python -c "import tomllib,pathlib; tomllib.loads(pathlib.Path('pyproject.toml').read_text())"` and `./.venv/bin/python -m pip install --dry-run . 2>&1 | tail -5` if pip supports it (else skip, note it).
3. **Pin `requirements.txt`** with `==` to the versions installed in `.venv` (`./.venv/bin/python -m pip freeze` filtered to our direct deps), **add `pyarrow==24.0.0`**, keep the header comment removed (pinning done). Direct deps: streamlit, litellm, pandas, krippendorff, pydantic, jinja2, python-dotenv, pyyaml, requests, python-docx, pytest, pyarrow.
4. **`CITATION.cff`** (cff-version 1.2.0): title "kodiak: LLM-assisted qualitative mass content analysis with reliability control", authors Schmidt/Noah and Diehl/Yannick, `license: MIT`, `repository-code`, `version: 0.1.0`, `date-released: 2026-07-06`, short abstract, keywords. Validate with `cffconvert` if installable in the venv without network trouble, else validate as YAML + against the CFF field list manually. Do **not** create `.zenodo.json` (it would override CFF — PUBLIKATIONSPLAN 0.4).
5. **`CHANGELOG.md`** — Keep-a-Changelog format, `## [0.1.0] - 2026-07-06` summarizing M1–M5 feature sets (one bullet per milestone theme).
6. **`CONTRIBUTING.md`** (EN): dev setup (venv, requirements, pytest), conventions digest (i18n-only user texts EN+DE, pathlib, no project-specific hardcoding, config via pydantic), how to add an importer, PR/issue flow, pointer to `docs/PROJEKTPLAN.md` + `CLAUDE.md`.
7. **`CODE_OF_CONDUCT.md`**: Contributor Covenant v2.1 verbatim; enforcement contact = the GitHub owner profile `https://github.com/nexusprojekts` (flagged for the owner to replace with an email if preferred).
8. **`.github/workflows/ci.yml`**: on push+PR; matrix `os: [ubuntu-latest, windows-latest]` × `python: ["3.11", "3.12"]`; `pip install -r requirements.txt`; `python -m pytest -q`. **`.github/ISSUE_TEMPLATE/bug_report.md` + `feature_request.md`** (EN, minimal).
9. **`docs/dev/AI_LOG.md`** (JOSS AI-disclosure groundwork): intro paragraph (purpose, per-milestone entries) + one entry per milestone M1 (2026-07-02), M2 (2026-07-05), M3/M4 (2026-07-06), M5 (2026-07-06): tools (Claude Code; Anthropic Claude models — orchestrator + implementation subagents), what was AI-generated (architecture drafts per human-approved plan, code, tests, docs), how verified (pytest suite, alpha reference values, deterministic mock E2E, owner review of plans/decisions). Honest, no marketing.

---

## 4. WP-B1 — Prompt stability module core (plan §8.9)

**Owns:** `kodiak/stability.py` (new), `kodiak/prompts.py`, `kodiak/coding.py`, `kodiak/config.py`, `kodiak/db.py`, `kodiak/workflow.py`, `kodiak/cli.py`, `kodiak/reports.py`, `kodiak/templates/report_reliabilitaet.html.j2`, `kodiak/templates/methodenbericht.md.j2`, `examples/beispiel_config.yaml`, `tests/test_stability.py` (new), plus additive cases in `tests/test_prompts.py`, `tests/test_config.py`, `tests/test_workflow.py`, `tests/test_reports.py`.

### 4.1 Config (`config.py`)

```python
class StabilitaetConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paraphrasen: int = Field(default=5, ge=1)
    subsample_n: int = Field(default=30, ge=2)
```

`Config` gains `stabilitaet: StabilitaetConfig = Field(default_factory=StabilitaetConfig)`. Add a commented `stabilitaet:` block to `examples/beispiel_config.yaml` (plan §6.1 shows the two keys).

### 4.2 Prompt template override (additive; `prompts.py`, `coding.py`)

- `build_system_prompt(codebuch, *, template: str | None = None)` — `None` → `SYSTEM_TEMPLATE` (`prompts.py:49`); otherwise format the given scaffold (same three slots `{kontext}/{codebuch}/{schema}`).
- `build_prompt(..., template: str | None = None)` passes through.
- `run_coding(..., system_template: str | None = None)` — forwarded to the `build_prompt` call at `coding.py:981`. Everything else (validation, resume, cost, logging) unchanged; the caller supplies a matching `prompt_version_id`.

### 4.3 `kodiak/stability.py` (new module)

```python
STABILITY_SEED = 12345
PARAPHRASE_FILENAME = "stabilitaet_paraphrasen.yaml"   # lives in the project root, next to config.yaml

@dataclass
class StabilityRunResult:
    json_path: Path | None          # ergebnisse/stabilitaet.json (None when nur_erzeugen)
    paraphrase_path: Path
    generated: bool                 # paraphrases freshly generated this call
    n_segments: int
    varianten: list[dict]           # [{"label": "Original"|"Paraphrase i", "hash": str, "prompt_version_id": int}]
    alphas: dict[str, dict[str, dict]]  # model -> variable -> {"alpha": float|None, "n_units": int, "n_varianten": int, "messniveau": str}
    warnings: list[str]

def generate_paraphrases(config: Config, codebuch: Codebuch, *, env: Mapping[str, str],
                         force_mock: bool = False) -> tuple[list[str], str]:
    """Returns (paraphrases, generator_name). n = config.stabilitaet.paraphrasen."""

def save_paraphrases(path: Path, paraphrasen: list[str], *, erzeugt_von: str) -> None
def load_paraphrases(path: Path) -> list[str]

def run_stability(db: Database, config: Config, codebuch: Codebuch, *, codebuch_raw: str,
                  env: Mapping[str, str], project_dir: Path, ergebnisse: Path,
                  n: int | None = None, force_mock: bool = False, nur_erzeugen: bool = False,
                  progress: Callable[[CodingProgress], None] | None = None,
                  log_dir: Path | None = None, seed: int = STABILITY_SEED) -> StabilityRunResult
```

**Paraphrase generation:** first active model (`config.aktive_modelle()[0]`; none → `KonfigurationsFehler`, reuse the existing no-active-model key). Meta-prompt (German, module constant — the scaffold itself is German): instruct the model to produce `n` rewordings of `SYSTEM_TEMPLATE`'s prose that (a) preserve meaning and role, (b) keep the literal placeholders `{kontext}`, `{codebuch}`, `{schema}` exactly once each, (c) return JSON `{"paraphrasen": ["...", ...]}`. Call via `make_provider` (`coding.py:546`) with `response_format()`; one retry on parse failure; then `ImportFehler`-analog `KodiakError` with `error.stability.erzeugung_fehlgeschlagen`. **Mock path** (`force_mock` or provider `mock`): deterministic variants — `SYSTEM_TEMPLATE` with `" (Mock-Paraphrase {i})"` appended to its first line, `i = 1..n` (valid scaffolds, distinct hashes; no LLM call).

**Validation** (`_validate_paraphrase`, applied to generated *and* loaded texts): parse with `string.Formatter` — the set of field names must be exactly `{"kontext","codebuch","schema"}` (each may appear once; anything else → `error.stability.paraphrase_ungueltig` with 1-based index). File-level problems (not YAML, missing `paraphrasen` list, empty) → `error.stability.datei_ungueltig`.

**File format** (`stabilitaet_paraphrasen.yaml`): `{erzeugt_am: iso, erzeugt_von: str, paraphrasen: [str, ...]}` — user-editable; edited texts hash to new prompt versions automatically.

**Run flow** (`run_stability`):
1. Paraphrase file exists → load+validate (`generated=False`); else generate, save, `generated=True`. `nur_erzeugen=True` → stop here (`json_path=None`, empty alphas).
2. Sample: ids from `db.iter_segments(only_relevant=config.relevanzfilter.aktiv)`; empty → `KodiakError` `error.stability.keine_segmente`; `sample = random.Random(seed).sample(ids, min(n or config.stabilitaet.subsample_n, len(ids)))`.
3. Variants = `[("Original", render_template_text())] + [(f"Paraphrase {i}", text_i)]`. For each: `pv_hash = prompt_version_hash(template_text, codebuch_raw)`; `pv_id = db.get_or_create_prompt_version(hash=pv_hash, template_text=template_text, codebook_yaml=codebuch_raw)`; `run_coding(db, config, codebuch, prompt_version_id=pv_id, env=env, progress=progress, force_mock=force_mock, segment_ids=set(sample), system_template=(None for Original / text_i), log_dir=log_dir)`. Resume is free via the UNIQUE constraint; `kostenlimit_eur` runtime stop applies unchanged.
4. Alpha across variants, per active model × variable: units = sample segments, "coders" = variants. Fetch each variant's codings via `db.codings_for_reliability(prompt_version_id=pv_id, variable=…, coder_types=["llm"], segment_ids=set(sample))`, keep the rows of this model's coder id, build the `variants × units` matrix (reuse `reliability.build_matrix`'s value-coercion rules: ordinal → float, nominal → category index; simplest correct route: assemble a values-dict per variant keyed by segment and call `krippendorff_alpha` on a hand-built `np.ndarray`, mirroring `build_matrix`'s missing-value handling with `np.nan`). `alpha=None` when < 2 variants have data or all values identical-degenerate per the library's rules (mirror `krippendorff_alpha`'s existing None semantics).
5. Write `ergebnisse/stabilitaet.json`:

```json
{"erzeugt_am": iso, "seed": 12345, "n_segmente": int, "segment_ids": [...],
 "n_paraphrasen": int, "varianten": [{"label", "hash", "prompt_version_id"}, ...],
 "paraphrasen_datei": "stabilitaet_paraphrasen.yaml",
 "modelle": {"<model>": {"<variable>": {"alpha", "n_units", "n_varianten", "messniveau"}}},
 "warnungen": [...]}
```

### 4.4 Analyze/report integration (`workflow.py`, `reports.py`, templates)

- **Fallback hardening:** `db.latest_prompt_version_id(*, template_text: str | None = None)` (additive; filters `WHERE template_text = ?` when given). Every fallback call in `workflow.py` (analyze + pruefliste import, `workflow.py:~134` area) passes `template_text=prompts.render_template_text()` so paraphrase versions can never be picked up. Paraphrase codings stay excluded from exports/alpha automatically (different pv hash).
- `run_analyze`: if `(ergebnisse / "stabilitaet.json").exists()`, load it into `summary["prompt_stabilitaet"]` (before the `reliabilitaet.json` write at `workflow.py:624`) and pass it to the report renderers. Absent file → no key, no section (module is strictly optional; **no** hint required).
- `render_reliability_report(..., prompt_stabilitaet: Mapping | None = None)` (additive param, `reports.py:486`); template gets a conditional section: heading `report.stab.titel`, note `report.stab.hinweis`, meta line `report.stab.meta`, table (`report.stab.spalte_*`) with one row per model × variable, alpha formatted `"{:.3f}"` or "–".
- `render_methods_report`: `_methods_context` derives a `prompt_stabilitaet` context entry from `analyze_summary`; `methodenbericht.md.j2` gets a conditional section `mb.stab.titel` + `mb.stab.text` + the same table in Markdown.
- Wording is fixed by §7 — the section is always labeled **diagnostic**; never present it as validity/reliability evidence (CLAUDE.md "Niemals").

### 4.5 CLI (`cli.py`)

New subcommand `stability` (help `cli.stability.help`), project options + `--mock` + `--n` (int, default None, help `cli.args.stability_n`) + `--nur-erzeugen` (store_true, dest `nur_erzeugen`, help `cli.args.nur_erzeugen`). `cmd_stability`: load config/codebuch, print a scaled estimate block (reuse `cli.code.cost_header/…` with `n = sample size`, per-model eur × number of variants), call `run_stability(...)` with `_make_progress_callback()`, then print `cli.stability.paraphrases_generated` or `.paraphrases_loaded`, `.sample_info`, `.result_header`, one `.result_row`/`.result_row_na` per model×variable, `.done`. Exit 0; `KodiakError` handled by `main` (exit 1). Update the CLI help line in `CLAUDE.md`'s command block? — **no**: orchestrator does CLAUDE.md.

### 4.6 Tests (`tests/test_stability.py` + additive)

- validation: paraphrase missing a slot / extra format field → `KodiakError` with `t("error.stability.paraphrase_ungueltig", index=…)`; broken YAML / missing list → `datei_ungueltig`.
- save/load roundtrip; mock generation: n distinct valid texts, deterministic.
- `run_stability` mock E2E on a tmp project (mock models, ~6 segments, n=5): creates 1+paraphrasen prompt versions with distinct hashes; codings count = n_sample × variants × models × variables; **alpha == 1.0** for every model/variable (MockLLM ignores the system prompt — hash over segment/variable/name only, `coding.py:532`); `stabilitaet.json` schema exact; second call inserts 0 new codings (resume); `nur_erzeugen` writes the file, codes nothing; empty DB → `error.stability.keine_segmente`; with `relevanzfilter.aktiv` + some irrelevant segments → sample only from relevant.
- fallback hardening: create main pv + paraphrase pvs (paraphrase pvs newer), then `latest_prompt_version_id(template_text=render_template_text())` returns the main pv; `run_analyze` on a hash-mismatch scenario falls back to the main pv, not a paraphrase pv.
- analyze integration: after a stability run + `run_analyze`, `reliabilitaet.json` has `prompt_stabilitaet` with the file's content; `reliabilitaet.html` contains `t("report.stab.titel")`; `methodenbericht.md` contains `t("mb.stab.titel")`; without `stabilitaet.json` neither appears. Exports contain **no** paraphrase-pv rows.
- `test_prompts.py`: `build_system_prompt(template=…)` override; identical codebook + different template → different `prompt_version_hash`.
- `test_config.py`: defaults (5/30), `ge` bounds, `extra="forbid"`.
- CLI: `stability --mock --n 4` on tmp project via `cli.main` → exit 0, output contains result header; `--nur-erzeugen` → file exists, no codings.

---

## 5. WP-B2 — Stability UI ("Erweitert" page)

**Owns:** `kodiak/ui/advanced.py` (new), `app.py`, `tests/test_ui_advanced.py` (new).

- Page registration exactly per the existing pattern (`app.py:96-108` wrapper, `st.Page(title=t("ui.sidebar.nav_advanced"))` at `app.py:158-163`, inserted into **both** `_pages` orderings + `_nav_pages` dict as `"advanced"`; post-setup position: after `results`, before `wizard`).
- `render(paths: ProjectPaths) -> None` layout (pattern: `pilot.py`):
  1. `st.title(t("ui.advanced.title"))`, subheader `ui.advanced.stab_titel`, `st.info(t("ui.advanced.stab_intro"))`.
  2. Controls: `st.number_input` (`key="adv_stab_n"`, default `config.stabilitaet.subsample_n`, label `ui.advanced.stab_n_label`), `st.checkbox` (`key="adv_stab_mock"`, label `ui.advanced.stab_mock`).
  3. Paraphrase management: if `stabilitaet_paraphrasen.yaml` missing → caption `ui.advanced.stab_no_paraphrases` + button `ui.advanced.stab_generate` (`key="adv_stab_generate"`, calls `generate_paraphrases` + `save_paraphrases`, honors mock checkbox). If present → caption `ui.advanced.stab_edit_hint`, one `st.text_area` per paraphrase (`key=f"adv_stab_para_{i}"`, label `ui.advanced.stab_paraphrase_label` with `i=i+1`), buttons `ui.advanced.stab_save` (`key="adv_stab_save"`, validate + save, success `ui.advanced.stab_saved`) and `ui.advanced.stab_regenerate` (`key="adv_stab_regen"`).
  4. Run: button `ui.advanced.stab_start` (`key="adv_stab_start"`) → background-thread pattern copied from `dashboard._start_code_thread`/`_render_progress` (`dashboard.py:359-448`), session bag key `"adv_stab_run"`, worker calls `run_stability(..., n=…, force_mock=…, log_dir=paths.log)`; spinner text `ui.advanced.stab_running`.
  5. Result: `st.success(t("ui.advanced.stab_done"))`, subheader `ui.advanced.stab_result_titel`, `st.dataframe` with columns from `report.stab.spalte_*` (model, variable, alpha, n, variants); validation errors surface via `st.error(str(exc))`.
- `tests/test_ui_advanced.py` (AppTest, pattern `test_ui_pilot.py`): page renders with intro; generate (mock) → file exists + text areas appear; edit a paraphrase to break a placeholder + save → `st.error` with the i18n text; valid save → success; start (mock) → result dataframe rows == models×variables and file `ergebnisse/stabilitaet.json` exists; DE smoke (`sprache: de` → German title).

---

## 6. WP-E — README bilingual + docs (plan §12) & WP-F — screenshots & WP-G — hardening

### WP-F (screenshots; runs before WP-E finishes)

**Owns:** `docs/assets/screenshots/**`, scratch project `projekte/screenshot-demo/` (gitignored; delete afterwards).

Build a demo project (EN) via CLI with `examples/` data (`init`, import, segment, `code --mock`, `pilot --mock`, review sample), boot `./.venv/bin/python -m streamlit run app.py --server.headless true --server.port 8599`, then try `./.venv/bin/python -m pip install playwright && ./.venv/bin/python -m playwright install chromium`; capture PNGs (≈1280×800, EN UI): `wizard_step1..7`, `dashboard`, `pilot`, `review`, `results`, plus one rendered document report and the reliability report (open the generated HTML files directly). Name files `wizard_1.png` … `report_reliability.png`. **If playwright/chromium cannot be installed offline: keep placeholders, write `docs/assets/screenshots/TODO.md`** listing every required shot (plan §12 fallback), and say so in your report. Never commit anything from `projekte/`.

### WP-E (README/docs; after WP-F)

**Owns:** `README.md`, `README.de.md` (new), `docs/methode.md`, `docs/methode.de.md` (new).

- `README.md` becomes the **English main version** (plan §12 structure): badges (CI workflow badge for `nexusprojekts/kodiak`, MIT, Python ≥3.11; DOI badge as HTML comment placeholder "activate after first Zenodo release"), workflow SVG at top, "What you need" checklist, numbered install (Windows/macOS separately, real clone URL), step-by-step along the 7 onboarding steps **each referencing its screenshot** (or the TODO note), "First result in 10 minutes" tutorial on `examples/` with mock, glossary (Codebuch, Segment, Krippendorff's Alpha, API key, Prompt, Intercoder-Reliabilität), FAQ/troubleshooting (red connection test, Ollama not running, missing `.env`, cost questions, which-file-goes-where), scientific pointer to `docs/methode.md`, "Cite this" (CITATION.cff reference), license, link to `README.de.md` at the very top ("Deutsche Version → README.de.md").
- `README.de.md`: full German equivalent (the current German README is the base — keep its good parts, extend to the same structure).
- `docs/methode.md` (EN main; German full version → `docs/methode.de.md`): what the tool does/doesn't do methodically; how to interpret alpha (incl. the customary ≥.800 / ≥.667 thresholds **with** Krippendorff's caveats); reportable vs. diagnostic; human×LLM as primary metric, LLM×LLM only "consistency between models"; the binding blindness rule (keep — it is referenced as binding elsewhere); filter FN estimation; prompt stability (diagnostic, Barrie/Palaiologou/Törnberg 2024); limitations (non-determinism, correlated errors, contamination, downstream bias/DSL, model deprecation); citation suggestion. Sources may be cross-checked against `docs/BELASTBARKEITS_REVIEW.md`.
- Keep both languages content-equal; no unexplained jargon (plan AC#9).

### WP-G (hardening audit)

**Owns:** `tests/test_hardening_m5.py` (new) + a findings report. Audit plan §11 against the suite (grep, don't rewrite): alpha vs. published reference values, beleg normalization, importer fixtures incl. real-structured Bundestag XML, config error messages, confusion/P-R-F1 hand-computed cases, sampling logic, notizen, FN estimation. Add **only** genuinely missing cases to the new file; list already-covered items in the report. Do not touch existing test files.

---

## 7. i18n additions (WP-I — owns `kodiak/i18n.py`; apply verbatim, EN first)

Naming: existing groups `cli.*`, `error.*`, `ui.*`, `report.*`, `mb.*` (check the methodenbericht template's actual prefix and reuse it if it differs from `mb.` — then tell WP-B1 in your report). Placeholders identical in EN/DE (test_i18n enforces). Literal braces doubled.

| key | EN | DE |
|---|---|---|
| `cli.code.cost_header` | `Estimated cost before start ({n_segments} segments):` | `Geschätzte Kosten vor dem Start ({n_segments} Segmente):` |
| `cli.code.cost_row` | `  {model}: ~{eur} EUR` | `  {model}: ~{eur} EUR` |
| `cli.code.cost_row_unknown` | `  {model}: unknown (no prices configured)` | `  {model}: unbekannt (keine Preise konfiguriert)` |
| `cli.code.cost_total` | `  Total: ~{eur} EUR` | `  Gesamt: ~{eur} EUR` |
| `cli.code.cost_limit_abort` | `Estimated cost (~{eur} EUR) exceeds the cost limit ({limit} EUR). Raise codierung.kostenlimit_eur in config.yaml or run with --trotzdem.` | `Geschätzte Kosten (~{eur} EUR) überschreiten das Kostenlimit ({limit} EUR). Erhöhe codierung.kostenlimit_eur in config.yaml oder starte mit --trotzdem.` |
| `cli.args.trotzdem` | `Start even if the estimated cost exceeds the cost limit` | `Auch starten, wenn die geschätzten Kosten das Kostenlimit überschreiten` |
| `error.folder_import.ordner_fehlt` | `Folder not found: {pfad}` | `Ordner nicht gefunden: {pfad}` |
| `error.folder_import.keine_dateien` | `No files matching '{muster}' found in {pfad}` | `Keine Dateien mit Muster '{muster}' in {pfad} gefunden` |
| `error.folder_import.lesefehler` | `Could not read {datei}: {grund}` | `Datei {datei} konnte nicht gelesen werden: {grund}` |
| `error.folder_import.metadaten_fehlt` | `Metadata CSV not found: {pfad}` | `Metadaten-CSV nicht gefunden: {pfad}` |
| `error.folder_import.metadaten_spalte_fehlt` | `Metadata CSV {datei} is missing the required column '{spalte}'` | `In der Metadaten-CSV {datei} fehlt die Pflichtspalte '{spalte}'` |
| `error.folder_import.datum_ungueltig` | `Invalid date '{wert}' for {datei} (expected YYYY-MM-DD)` | `Ungültiges Datum '{wert}' für {datei} (erwartet JJJJ-MM-TT)` |
| `error.folder_import.regex_ungueltig` | `datum_regex must contain the named groups 'jahr', 'monat' and 'tag': {regex}` | `datum_regex muss die benannten Gruppen 'jahr', 'monat' und 'tag' enthalten: {regex}` |
| `ui.wizard.importer_desc_txt_folder` | `Text files from a folder — one file per document` | `Textdateien aus einem Ordner — eine Datei pro Dokument` |
| `ui.wizard.importer_desc_docx_folder` | `Word documents (.docx) from a folder — one file per document` | `Word-Dokumente (.docx) aus einem Ordner — eine Datei pro Dokument` |
| `cli.stability.help` | `Prompt stability module: code a subsample with paraphrased prompts (diagnostic)` | `Prompt-Stabilitätsmodul: codiert ein Subsample mit paraphrasierten Prompts (diagnostisch)` |
| `cli.args.stability_n` | `Subsample size (default: stabilitaet.subsample_n)` | `Größe des Subsamples (Default: stabilitaet.subsample_n)` |
| `cli.args.nur_erzeugen` | `Only generate the paraphrase file, do not code` | `Nur die Paraphrasen-Datei erzeugen, nicht codieren` |
| `cli.stability.paraphrases_generated` | `Generated {n} paraphrases -> {pfad} (editable; re-run to use edited versions)` | `{n} Paraphrasen erzeugt -> {pfad} (editierbar; erneut ausführen, um bearbeitete Fassungen zu nutzen)` |
| `cli.stability.paraphrases_loaded` | `Loaded {n} paraphrases from {pfad}` | `{n} Paraphrasen aus {pfad} geladen` |
| `cli.stability.sample_info` | `Coding a subsample of {n} segments with {v} prompt variants per model` | `Codiere Subsample von {n} Segmenten mit {v} Prompt-Varianten je Modell` |
| `cli.stability.result_header` | `Inter-prompt reliability (diagnostic, not a validity claim):` | `Inter-Prompt-Reliabilität (diagnostisch, kein Validitätsnachweis):` |
| `cli.stability.result_row` | `  {model} / {variable}: alpha={alpha} (n={n_units}, variants={n_varianten})` | `  {model} / {variable}: Alpha={alpha} (n={n_units}, Varianten={n_varianten})` |
| `cli.stability.result_row_na` | `  {model} / {variable}: alpha not computable (n={n_units})` | `  {model} / {variable}: Alpha nicht berechenbar (n={n_units})` |
| `cli.stability.done` | `Stability results written to {pfad}` | `Stabilitätsergebnisse geschrieben nach {pfad}` |
| `error.stability.keine_segmente` | `No segments available for the stability subsample. Run import and segment first; with an active relevance filter, run filter first.` | `Keine Segmente für das Stabilitäts-Subsample verfügbar. Erst import und segment ausführen; bei aktivem Relevanzfilter zuerst filter.` |
| `error.stability.paraphrase_ungueltig` | `Paraphrase {index} is invalid: it must contain the placeholders {{kontext}}, {{codebuch}} and {{schema}} exactly once each` | `Paraphrase {index} ist ungültig: sie muss die Platzhalter {{kontext}}, {{codebuch}} und {{schema}} jeweils genau einmal enthalten` |
| `error.stability.erzeugung_fehlgeschlagen` | `Paraphrase generation failed: {grund}` | `Paraphrasen-Erzeugung fehlgeschlagen: {grund}` |
| `error.stability.datei_ungueltig` | `Paraphrase file {pfad} is invalid: {grund}` | `Paraphrasen-Datei {pfad} ist ungültig: {grund}` |
| `report.stab.titel` | `Prompt stability (diagnostic)` | `Prompt-Stabilität (diagnostisch)` |
| `report.stab.hinweis` | `Krippendorff's alpha across prompt paraphrases (inter-prompt reliability, cf. Barrie, Palaiologou & Törnberg 2024). Diagnostic only — not evidence of validity or of the reliability of the coded data.` | `Krippendorff's Alpha über Prompt-Paraphrasen (Inter-Prompt-Reliabilität, vgl. Barrie, Palaiologou & Törnberg 2024). Rein diagnostisch — kein Nachweis von Validität oder Reliabilität der codierten Daten.` |
| `report.stab.meta` | `{v} prompt variants (original + {p} paraphrases), subsample of {n} segments, seed {seed}.` | `{v} Prompt-Varianten (Original + {p} Paraphrasen), Subsample von {n} Segmenten, Seed {seed}.` |
| `report.stab.spalte_modell` | `Model` | `Modell` |
| `report.stab.spalte_variable` | `Variable` | `Variable` |
| `report.stab.spalte_alpha` | `Alpha (across prompts)` | `Alpha (über Prompts)` |
| `report.stab.spalte_n` | `n segments` | `n Segmente` |
| `report.stab.spalte_varianten` | `Prompt variants` | `Prompt-Varianten` |
| `mb.stab.titel` | `Prompt stability (diagnostic)` | `Prompt-Stabilität (diagnostisch)` |
| `mb.stab.text` | `The system prompt scaffold was paraphrased {p} times (codebook definitions, categories, distinction rules and anchor examples unchanged verbatim). A random subsample of {n} segments was coded with each prompt variant by every active model; Krippendorff's alpha across the variants measures inter-prompt reliability (Barrie, Palaiologou & Törnberg 2024). These values are diagnostic and are not evidence of validity or of the reliability of the coded data.` | `Das System-Prompt-Gerüst wurde {p}-mal paraphrasiert (Codebuch-Definitionen, Kategorien, Abgrenzungsregeln und Ankerbeispiele blieben wörtlich unverändert). Ein Zufalls-Subsample von {n} Segmenten wurde mit jeder Prompt-Variante von jedem aktiven Modell codiert; Krippendorff's Alpha über die Varianten misst die Inter-Prompt-Reliabilität (Barrie, Palaiologou & Törnberg 2024). Diese Werte sind diagnostisch und kein Nachweis von Validität oder Reliabilität der codierten Daten.` |
| `ui.sidebar.nav_advanced` | `Advanced` | `Erweitert` |
| `ui.pages.advanced` | `Advanced` | `Erweitert` |
| `ui.advanced.title` | `Advanced` | `Erweitert` |
| `ui.advanced.stab_titel` | `Prompt stability module` | `Prompt-Stabilitätsmodul` |
| `ui.advanced.stab_intro` | `Codes a random subsample with paraphrased system prompts and computes Krippendorff's alpha across the paraphrases (inter-prompt reliability). Diagnostic only — not part of the standard workflow and not a validity claim. Codebook definitions, categories, distinction rules and anchor examples stay verbatim.` | `Codiert ein Zufalls-Subsample mit paraphrasierten System-Prompts und berechnet Krippendorff's Alpha über die Paraphrasen (Inter-Prompt-Reliabilität). Rein diagnostisch — kein Teil des Standard-Workflows und kein Validitätsnachweis. Codebuch-Definitionen, Kategorien, Abgrenzungsregeln und Ankerbeispiele bleiben wörtlich unverändert.` |
| `ui.advanced.stab_n_label` | `Subsample size` | `Subsample-Größe` |
| `ui.advanced.stab_mock` | `Use mock LLM (test run)` | `Mock-LLM verwenden (Testlauf)` |
| `ui.advanced.stab_generate` | `Generate paraphrases` | `Paraphrasen erzeugen` |
| `ui.advanced.stab_regenerate` | `Regenerate paraphrases` | `Paraphrasen neu erzeugen` |
| `ui.advanced.stab_paraphrase_label` | `Paraphrase {i}` | `Paraphrase {i}` |
| `ui.advanced.stab_save` | `Save paraphrases` | `Paraphrasen speichern` |
| `ui.advanced.stab_saved` | `Paraphrases saved to {pfad}` | `Paraphrasen gespeichert unter {pfad}` |
| `ui.advanced.stab_start` | `Start stability run` | `Stabilitätslauf starten` |
| `ui.advanced.stab_running` | `Stability run in progress ...` | `Stabilitätslauf läuft ...` |
| `ui.advanced.stab_done` | `Stability run finished. Results appear in the reliability report after the next analyze run.` | `Stabilitätslauf abgeschlossen. Die Ergebnisse erscheinen nach dem nächsten Analyze-Lauf im Reliabilitätsbericht.` |
| `ui.advanced.stab_result_titel` | `Inter-prompt reliability (diagnostic)` | `Inter-Prompt-Reliabilität (diagnostisch)` |
| `ui.advanced.stab_no_paraphrases` | `No paraphrase file yet — generate paraphrases first.` | `Noch keine Paraphrasen-Datei — erzeuge zuerst Paraphrasen.` |
| `ui.advanced.stab_edit_hint` | `You can edit the paraphrases before the run; the placeholders {{kontext}}, {{codebuch}} and {{schema}} must remain.` | `Die Paraphrasen können vor dem Lauf bearbeitet werden; die Platzhalter {{kontext}}, {{codebuch}} und {{schema}} müssen erhalten bleiben.` |

WP-I also: run `tests/test_i18n.py` (placeholder parity) and render-test the two doubled-brace keys (`t()` must not raise).

---

## 8. Waves (disjoint file ownership)

| Wave | Agents (parallel) | Gate |
|---|---|---|
| 1 | **WP-A** (importers), **WP-C** (Parquet+CLI cost), **WP-D** (packaging/templates move), **WP-I** (i18n) | orchestrator diff review + full pytest |
| 2 | **WP-B1** (stability core), **WP-F** (screenshots), **WP-G** (hardening audit) | orchestrator review + full pytest |
| 3 | **WP-B2** (stability UI), **WP-E** (README/docs) | orchestrator review + full pytest |
| 4 | acceptance: full pytest, CLI E2E on `examples/` with mock incl. `stability --mock` + Parquet outputs + DE switch, headless UI boot, §15 check | CLAUDE.md/ENTSCHEIDUNGEN updates (orchestrator) |

File-ownership conflicts checked: `cli.py` WP-C (wave 1) → WP-B1 (wave 2) sequential; `reports.py` WP-D one-line (wave 1) → WP-B1 (wave 2) sequential; `i18n.py` only WP-I; `forms.py` only WP-A; templates `.j2` only WP-B1 (after WP-D's move).

## 9. Acceptance mapping (plan §15)

- AC#1/#2: wave 4 E2E incl. new outputs (`datensatz.parquet`, `datensatz_wide.parquet`, `zeitreihe.parquet`) + `pip`-installable metadata.
- AC#7: txt/docx importers configurable without code changes.
- AC#8: Parquet/stability never require time settings.
- AC#9: README structure per §12, tested against the tutorial path.
- AC#13: every new key EN+DE; DE smoke in wave 4.
- "Niemals": stability & LLM×LLM wording is fixed as *diagnostic/consistency* (§7); no dissens-based reportable values touched; no real personal data in fixtures.

## 10. Post-review amendments

1. **(Wave 1, WP-I)** The two wizard importer-description keys follow the existing forms.py pattern and are named **`ui.wizard.step2.importer_txt_folder`** / **`ui.wizard.step2.importer_docx_folder`** (supersedes §7's draft names `ui.wizard.importer_desc_*`). All M5 keys live in catalog "GROUP E".
2. **(Wave 1, WP-I)** The methodenbericht template uses the `report.methode.*` key prefix; the stability keys stay `mb.stab.*` as specified — WP-B1 wires them into `methodenbericht.md.j2` under the new prefix group (no rename).
3. **(Wave 1, orchestrator)** `kodiak.__version__` bumped 0.0.1 → 0.1.0 to match `pyproject.toml`.
4. **(Wave 2, WP-B1)** A corrupt `ergebnisse/stabilitaet.json` is silently skipped by `run_analyze` (no key, no section) — a stability artifact must never break analyze. `StabilityRunResult.warnings` defaults to `[]`. The paraphrase meta-prompt lives as German module constants (`_META_SYSTEM`/`_meta_user`) built by concatenation (never `str.format`), so literal placeholder braces survive.
5. **(Wave 3, WP-B2)** `tests/test_app.py`'s exact nav-key assertion was minimally extended with `"advanced"` (direct consequence of the mandated registration). Pilot-page fix: `st.rerun()` after the background thread's result is stowed removes the stale "running" banner; the advanced page uses the same pattern. `forms.py` now shows a wizard step-2 caption for every importer with a `ui.wizard.step2.importer_<name>` catalog key (sentinel never displayed).
6. **(Wave 4, acceptance)** Full suite 625 passed; mock E2E verified: cost block (EN/DE), `stability --mock` alpha 1.000 across 6 variants, all §8.8 outputs incl. 3 Parquet twins, paraphrase exclusion (80 rows, single pv hash), resume idempotent, headless boot HTTP 200. Known cosmetic leftovers (not fixed in M5): `zeitreihe.parquet` missing from the printed export list; `review --import-datei` resolves relative paths against the CWD; `workflow.svg` labels are German-only.
