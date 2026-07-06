# kodiak — Milestone M2 Implementation Design

Scope (plan §13.2): i18n infrastructure (`kodiak/i18n.py`, EN/DE catalog, `sprache` config
field + UI switcher, migration of German M1 CLI/error texts incl. test conversion),
onboarding wizard (plan §7, seven steps), dashboard with workflow cards, live run
progress, connection tests. Acceptance criteria: plan §15 #1 and #13; #2–#8 must stay
green (regression). M1_CONTRACT.md §0 and §6 remain binding; §1 signatures stay frozen —
every M2 change to an M1 module is additive or message-text-only, except the two
sanctioned relaxations in §2.2 below.

## 0. Cross-cutting conventions (extends M1_CONTRACT §0)

- **Every string that reaches stdout, stderr, argparse help, or the Streamlit UI goes
  through `kodiak.i18n.t(key, **params)`.** English is the default and reference
  language; German is fully maintained. No agent invents catalog keys: keys come from
  §6 of this contract or from the generated appendix §10. If you need a key that does
  not exist, list it in your final report (key, EN, DE proposal) — do NOT add it to
  `i18n.py` yourself and do NOT hardcode the string.
- **NOT i18n (stays German verbatim, do not touch):**
  - Prompt templates and everything hashed into `prompt_version` (`prompts.py`:
    `SYSTEM_TEMPLATE`, `_SCHEMA_DESCRIPTION`, segment markers, `_render_*`,
    `build_user_prompt` texts, `(kein zusätzlicher Kontext angegeben)`).
  - Content-validation reason strings in `coding.py` (`_validate_one`,
    `validate_codierung`, `parse_response` messages, `_build_hint`, the
    `Keine Codierung …` variants, `Antwort nicht lesbar: {exc}`, MockLLM rationale
    `Automatisch erzeugte Testcodierung (Mock).`). Rationale: they are stored in
    `codings.error` (data layer) AND injected into the LLM retry prompt — localizing
    them would make the retry prompt language depend on the UI language.
  - Data/schema vocabulary: CSV column names (`datum`, `belege`, `begruendung`,
    `stratum`, `codierer`, `konsens__*`), stratum values `zufall`/`dissens`/`gefiltert`,
    `coder_group` values `llm`/`llm+mensch`, `messniveau` values, `segment_set` values,
    YAML config keys. These are identifiers, not display text (same v1 policy as YAML
    keys). Display layers MAY render localized labels next to them via catalog keys.
  - Internal invariant errors (`reliability.py` raw `ValueError`s) — dev-facing,
    leave as-is.
- **Exceptions**: the `KodiakError` hierarchy is unchanged. Raise sites render the
  message at raise time via `t(...)` and pass the rendered string to the exception.
  Messages raised before any config is loaded render in the current default language.
- **Language resolution order**:
  - CLI: `main()` starts with `set_language(os.environ.get("KODIAK_SPRACHE", "en"))`
    (graceful fallback for invalid values); each `cmd_*` calls
    `set_language(config.sprache)` immediately after `load_config` succeeds. Argparse
    help therefore renders in the startup language (EN unless `KODIAK_SPRACHE` is set) —
    accepted and documented.
  - UI: `app.py` applies, in order: session override (no project open) → `config.sprache`
    (project open) → `"en"`. The sidebar switcher with an open project writes
    `config.sprache` via `save_config` and reruns.
- **Streamlit imports only under `app.py` and `kodiak/ui/`** — core modules
  (`kodiak/*.py` except `ui/`) must never import streamlit.
- **No new dependencies.** Streamlit ≥ 1.40 (already required) provides
  `st.navigation`/`st.Page` and `streamlit.testing.v1.AppTest`.
- **German UI copy uses the informal du-Form** (consistent with `.env.example`),
  sentence case, no exclamation marks.
- **Tests run with default language EN.** Migrated tests assert `t("key", ...)` output
  or EN reference substrings — never German literals (except dedicated language-switch
  tests that call `set_language("de")` and the untouched prompt-layer tests).
- `pathlib` everywhere; nothing project-specific hardcoded; the date-optional minimal
  path (plan §1) must remain free of any time-series requirement in wizard + dashboard.

## 1. `kodiak/i18n.py` — catalog + API (Wave 1)

```python
"""Lightweight EN/DE catalog for all user-facing texts. No external deps."""

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "de")

CATALOG: dict[str, dict[str, str]] = {
    # "area.scope.slug": {"en": "...", "de": "..."},
}

def set_language(lang: str) -> None: ...   # unsupported/None → DEFAULT_LANGUAGE (never raises)
def get_language() -> str: ...
def t(key: str, /, **params: object) -> str: ...
```

Semantics of `t` (AC #13):
1. `entry = CATALOG.get(key)`; if `entry` is None → return `"⟪" + key + "⟫"` (visible,
   no crash, params ignored).
2. `text = entry.get(get_language()) or entry.get("en")`; if neither exists → `⟪key⟫`.
3. Return `text.format(**params)` — placeholders are named `str.format` fields only.
   A missing param raises `KeyError` (programming error; tests enforce placeholder
   parity, so this cannot happen for catalog-conformant calls).

Module-level `_current_language` global; reads are lock-free (safe: worker threads only
read). Key naming: `cli.<command>.<slug>`, `error.<module>.<slug>`,
`ui.<page>.<slug>`, `ui.wizard.step<N>.<slug>`, `ui.common.<slug>`. One key per
distinct string; duplicated M1 literals collapse to one key (e.g. the two
`Datei muss ein YAML-Mapping enthalten` sites). German M1 texts are kept **verbatim**
(including dashes); English texts are faithful translations authored by the Wave-1
agent and reviewed by the orchestrator. The Wave-1 agent appends the complete migrated
key table to this file as §10.

## 2. `kodiak/config.py` — additions (Wave 2, agent CONFIG)

### 2.1 New field

```python
class Config(BaseModel):
    sprache: Literal["en", "de"] = "en"        # new, top-level; YAML key "sprache"
```

### 2.2 Sanctioned relaxations (the only frozen-signature deviations, decision-logged)

```python
    import_: ImportConfig | None = Field(default=None, alias="import")   # was required
    modelle: list[ModellConfig] = Field(default_factory=list)            # was required
```

Rationale: plan §7 — every wizard step persists into `config.yaml`, and the wizard is
resumable, so partially-complete configs must load. Guards move to the consumers
(§3: `run_import` raises `KonfigurationsFehler` via `t("error.config.importer_missing")`
when `import_` is None; `run_code` raises via `t("error.config.no_active_models")` when
`aktive_modelle()` is empty). No other plan-§6.1 fields are added in M2
(`stichprobe_min_n`, `gefiltert_*`, `stabilitaet` stay rejected by `extra="forbid"`
until M3/M5 wire them — a clear validation error beats a silently ignored setting).

### 2.3 New functions

```python
def config_from_yaml(text: str, *, dateiname: str = "config.yaml") -> Config
def codebuch_from_yaml(text: str, *, dateiname: str = "codebuch.yaml") -> Codebuch
# load_config / load_codebuch are refactored to read the file then delegate to these
# (public behavior unchanged); the *_from_yaml functions raise KonfigurationsFehler
# with the same friendly messages, so the UI can validate pasted YAML.

def dump_config_yaml(config: Config) -> str
def dump_codebuch_yaml(codebuch: Codebuch) -> str
# model_dump(mode="json", by_alias=True, exclude_none=True) → yaml.safe_dump(
#   sort_keys=False, allow_unicode=True). Round-trip invariant (tested):
#   config_from_yaml(dump_config_yaml(c)) == c  (same for codebuch).

def save_config(config: Config, path: Path) -> None      # writes dump, UTF-8
def save_codebuch(codebuch: Codebuch, path: Path) -> None

def init_project(name_or_path: str, *, cwd: Path | None = None) -> ProjectPaths
# resolve_project_dir + mkdir the full tree (eingang, extern, ergebnisse, log, parents).
# Creates NO files. Raises KonfigurationsFehler (key error.project.exists) if
# config.yaml already exists in the target. Idempotent on bare directories.
```

**Codebook hash discipline**: `prompt_version` hashes the *verbatim* file text. UI code
must therefore (a) write user-pasted YAML text verbatim, (b) when saving from the form
editor, skip the write if `dump_codebuch_yaml(model)` equals the current file text.
`save_codebuch` itself stays dumb; the skip lives in the UI layer (§5.3).

### 2.4 Migration

All user-facing strings from the inventory (appendix §10, module config.py) move to
`t()` calls; `_format_pydantic_errors` branches become keys (pydantic's raw English
`msg` passthrough in the fallback branch remains passthrough). `examples/
beispiel_config.yaml` gains a `sprache: en` line (with `# en | de` comment) directly
above `projekt:`.

## 3. `kodiak/workflow.py` (new) + `kodiak/cli.py` adaptation (Wave 2, agent CLI)

Extract the orchestration bodies of `cmd_import`/`cmd_segment`/`cmd_code`/`cmd_analyze`
into a UI-consumable module. `cmd_*` become thin adapters (argparse Namespace → workflow
call → localized prints, same output content and exit codes as M1). `cmd_review` stays
in `cli.py` unchanged apart from string migration (the review UI arrives in M3).

```python
# kodiak/workflow.py  — no streamlit imports, no printing; raises KodiakError subclasses
from dataclasses import dataclass, field

@dataclass
class ImportResult:
    n_new: int
    n_skipped: int

@dataclass
class SegmentResult:
    n_segments: int
    n_documents: int
    long_segments: list[tuple[str, int]]   # (document source_id, segment position)

@dataclass
class CodeResult:
    stats: dict[str, dict]                 # run_coding return value, verbatim
    paused: bool                           # any model ended with status='error'
    prompt_version_id: int

@dataclass
class AnalyzeResult:
    reports: list[tuple[str, "ReliabilityReport"]]   # (localized title, report)
    warnings: list[str]                    # localized, in emission order
    export_paths: list[Path]               # datensatz*.csv + reliabilitaet.json
    prompt_version_id: int
    used_fallback_version: bool            # True when latest_prompt_version fallback hit

def run_import(db: Database, config: Config, *, project_dir: Path) -> ImportResult
def run_segment(db: Database, config: Config) -> SegmentResult
def ensure_prompt_version(db: Database, codebuch_raw: str) -> int
def run_code(db: Database, config: Config, codebuch: Codebuch, *, codebuch_raw: str,
             env: Mapping[str, str],
             progress: Callable[[CodingProgress], None] | None = None,
             force_mock: bool = False) -> CodeResult
def run_analyze(db: Database, config: Config, codebuch: Codebuch, *,
                codebuch_raw: str, ergebnisse: Path) -> AnalyzeResult
```

Binding behavior:
- `run_import` raises `KonfigurationsFehler` (`error.config.importer_missing`) when
  `config.import_` is None. `run_code` raises (`error.config.no_active_models`) when no
  active models (mock runs count the models they mock — the check runs on
  `config.aktive_modelle()` regardless of `force_mock`).
- `run_analyze` preserves every M1_CONTRACT §6.9/§6.11 behavior: reportable block
  strictly over `stratum=='zufall'`; diagnostic block; human block requires human
  codings under the analyzed prompt version; prompt version resolved via active
  codebook hash with warned fallback; writes `reliabilitaet.json` (unchanged shape)
  and calls `export_all`. All former stderr warnings become localized strings in
  `AnalyzeResult.warnings`; `cmd_analyze` prints them to stderr (parity), the
  dashboard shows them as `st.warning`.
- `run_code` = ensure_prompt_version + `coding.run_coding(...)` passthrough (env,
  progress, force_mock forwarded verbatim).
- `cmd_init` is refactored onto `config.init_project` + template copying (same output).
- `tests/conftest.py` stays owned by this agent (M1_CONTRACT §6.13).

## 4. `kodiak/coding.py` + `kodiak/db.py` additions (Wave 2, agents CODING / DATA)

### 4.1 `coding.test_connection` (agent CODING)

```python
def test_connection(modell: ModellConfig, *, env: Mapping[str, str]) -> tuple[bool, str]
```

- `provider == "mock"` → `(True, "mock")` immediately, no network.
- Missing key (per `make_provider` rules) → `(False, str(SchluesselFehlt))` — do not raise.
- Otherwise build a `LiteLLMProvider` and issue ONE minimal completion (system
  `"Connection test."`, user `"Reply with OK."`, no response_format, no backoff/retry —
  fast feedback is the point). Success → `(True, <model reply stripped, max 100 chars>)`.
  Any exception → `(False, <_provider_error_message(exc, modell)>)` (reuses the existing
  Ollama-hint logic, now localized).
- The returned detail string is technical payload; the UI wraps it in
  `ui.wizard.step5.test_ok` / `test_fail`.

Also: migrate this module's stdout/stderr-facing strings per §10 (i.e.
`SchluesselFehlt` message, `_provider_error_message` texts) — and ONLY those (see §0
exclusions; validation reasons stay German).

### 4.2 `Database` helpers (agent DATA, additive; schema untouched — no migration note needed)

```python
def count_codings(self, *, prompt_version_id: int | None = None,
                  valid: bool | None = None) -> int
def list_runs(self, *, limit: int | None = None) -> list[sqlite3.Row]
# runs JOIN coders (columns: all runs.*, coder_name, coder_type),
# ORDER BY runs.id DESC, LIMIT if given.
def coding_stats_by_coder(self, *, prompt_version_id: int | None = None) -> list[sqlite3.Row]
# columns: coder_id, name, type, n_valid, n_invalid — aggregated over codings
# (filtered to prompt_version_id when given), ORDER BY name.
```

## 5. UI architecture (Wave 3)

Streamlit code lives in `app.py` (entry) + package `kodiak/ui/`. Pages are functions
`render(...)`; navigation via `st.navigation`/`st.Page`.

### 5.1 `app.py` (agent FOUNDATION)

Sequence per script run:
1. `st.set_page_config(page_title="kodiak", layout="wide")`.
2. `load_dotenv()` (cwd chain); after project selection additionally
   `load_dotenv(<project>/.env, override=False)`.
3. Sidebar: title "kodiak", project selectbox (`state.list_projects()` +
   `ui.sidebar.new_project` entry), language switcher (`state.language_switcher()`).
4. Apply language (`state.apply_language`).
5. Routing: no project selected or wizard not done → wizard page is default. Pages:
   Dashboard (`ui.sidebar.nav_dashboard`), Setup wizard (`ui.sidebar.nav_wizard`),
   Settings (`ui.sidebar.nav_settings`). Page bodies imported lazily inside the page
   functions (keeps `app.py` importable while wizard/dashboard modules are absent).
6. Page-level `try/except KodiakError as e: st.error(str(e))`.

### 5.2 `kodiak/ui/state.py` (agent FOUNDATION)

```python
def list_projects(cwd: Path | None = None) -> list[str]
# sorted dir names under <cwd>/projekte containing config.yaml or projekt.db; [] if none.
def set_project(name: str) -> None                    # st.session_state["projekt"] = name
def get_paths(cwd: Path | None = None) -> ProjectPaths | None
def load_config_safe(paths) -> tuple[Config | None, str | None]    # (cfg, err_msg)
def load_codebuch_safe(paths) -> tuple[Codebuch | None, str | None]
def get_db(paths) -> Database          # st.cache_resource keyed by str(paths.db)
def ui_state_load(paths) -> dict       # <root>/.ui_state.json; {} when absent/corrupt
def ui_state_save(paths, **updates) -> None   # merge + write JSON (keys: wizard_step:int 1-7, wizard_done:bool)
def write_env_key(env_path: Path, name: str, value: str) -> None
# create file if missing; replace existing "NAME=..." line else append; also set os.environ[name].
def apply_language(config: Config | None) -> None
def language_switcher(paths: ProjectPaths | None, config: Config | None) -> None
# sidebar selectbox EN/Deutsch; project open + change → config.sprache updated via
# save_config + set_language + st.rerun; no project → session override only.
```

`.ui_state.json` lives inside the project folder (already gitignored via `projekte/`);
it is UI-only state, deliberately not in the DB.

### 5.3 `kodiak/ui/forms.py` (agent WIZARD) — reusable section forms

Shared protocol: each form renders widgets pre-filled from the passed config/codebook,
with its own submit button labeled `submit_label`; returns the updated object on
submit, else `None`. `key_prefix` namespaces widget keys (wizard vs settings).

```python
def datenquelle_form(config: Config, *, paths: ProjectPaths, submit_label: str,
                     key_prefix: str = "") -> Config | None
def segmentierung_form(config: Config, *, paths: ProjectPaths, db: Database | None,
                       submit_label: str, key_prefix: str = "") -> Config | None
def codebuch_form(codebuch_raw: str | None, *, paths: ProjectPaths, submit_label: str,
                  key_prefix: str = "") -> str | None      # returns YAML text to write
def modelle_form(config: Config, *, paths: ProjectPaths, submit_label: str,
                 key_prefix: str = "") -> Config | None
def pruefung_form(config: Config, *, submit_label: str, key_prefix: str = "") -> Config | None
def auswertung_form(config: Config, *, paths: ProjectPaths, submit_label: str,
                    key_prefix: str = "") -> Config | None
def projekt_form(config: Config, *, submit_label: str, key_prefix: str = "") -> Config | None
```

Form behaviors (binding):
- **datenquelle**: importer selectbox from `available_importers()` (+ description
  caption); `st.file_uploader` saving into `paths.eingang` (bytes written, then
  success message); live list of files in `paths.eingang` with refresh; for
  `generic_csv`: file selectbox from eingang + column mapping (id/text/date-optional/
  meta-multiselect) read from the CSV header via pandas; params stored with
  project-relative path (`daten/eingang/<file>`); "Test import (10 documents)" button:
  `get_importer(...).load(params, project_dir=paths.root)` → `itertools.islice(…, 10)`
  → `st.dataframe` preview (source_id, date, text truncated 200 chars) — never writes
  to the DB.
- **segmentierung**: strategy selectbox (`ganzer_text`, `absaetze`, `regex`;
  `zusammenhaengend` visible but disabled with "(v2)" caption), `min_zeichen`
  number_input, regex text_input shown iff strategy == regex. Preview: document picker
  (from DB if imported, else from a fresh 10-doc test import when configured) →
  `segmenter.segment(...)` → count + first segments with char ranges. Relevance filter
  sub-section: aktiv toggle + honest caption (LLM stage runs from M4), methode select,
  keywords text_area (one per line), model-name text_input; keyword hit-rate preview
  button: lowercase substring match over the previewed segments →
  `ui.wizard.step3.keyword_result`.
- **codebuch**: two tabs. *Form editor*: kontext text_area; variables in expanders
  (name, typ selectbox, beschreibung; categories as dynamic rows: wert
  (number_input if ordinal else text_input), label, farbe color_picker, definition,
  abgrenzung, beispiele positiv/negativ text_areas one-per-line); add/remove variable
  and category buttons; edits live in `st.session_state` until submit. *YAML tab*:
  text_area prefilled with current raw text + validate button (`codebuch_from_yaml`;
  success shows variable count, failure shows the KonfigurationsFehler). Both tabs:
  quality warning when any category lacks definition/abgrenzung/anchor examples
  (plan §6.2), live prompt preview expander (`build_system_prompt`). Submit returns
  YAML text: verbatim from the YAML tab; `dump_codebuch_yaml(model)` from the editor.
  Caller (wizard/settings) skips the write when the text equals the current file
  content (§2.3 hash discipline) and warns that saving a changed codebook creates a
  new prompt version (`ui.wizard.step4.new_version_hint`).
- **modelle**: configured models listed in expanders (all `ModellConfig` fields;
  provider selectbox `openai_compatible|anthropic|ollama` — `mock` is not offered;
  base_url shown for openai_compatible; key: env-var-name input + password input whose
  non-empty value goes to `write_env_key(paths.root / ".env", …)` and never into
  config; prices optional; aktiv checkbox; remove button). "Add model" section with
  the same fields. Per model: "Test connection" button →
  `coding.test_connection(modell, env=os.environ)` → `st.success(t("….test_ok", …))` /
  `st.error(t("….test_fail", …))`; Ollama caption with `ollama serve` hint. Warnings:
  0 active models → `step5.warn_none` (error-level); 1–2 active → `step5.warn_few`.
- **pruefung**: stichprobe_prozent number_input (0–100, step 1.0), dissens checkbox,
  blind checkbox, plus `codierung.wiederholungen` number_input (min 1) — k belongs to
  this step per plan §7.6 even though it lives under `codierung` in the YAML.
- **auswertung**: zeiteinheit selectbox with localized labels (stored values stay
  `keine|woche|monat|quartal|jahr`), prominent caption that "none" is fully supported
  (date-optional principle); datumsfeld text_input shown iff zeiteinheit != keine
  (default `date`); external series: uploader into `paths.extern` + name input +
  add/remove list + caption `step7.extern_note` (merged from M4).
- **projekt**: name + beschreibung inputs (rename changes `projekt.name` only, never
  the folder).

### 5.4 `kodiak/ui/wizard.py` (agent WIZARD)

```python
def render_landing() -> None   # no project: intro + create-project form (step 1)
def render(paths: ProjectPaths | None) -> None
```

- Landing (also wizard step 1 when no project): name (validated:
  `^[A-Za-z0-9_-]+$`, else `step1.err_invalid_name`), beschreibung; create button →
  `init_project` → minimal `Config(projekt=…, sprache=<current UI language>)` →
  `save_config` → `set_project` → `ui_state_save(wizard_step=2)` → rerun. Existing
  project dir with config → `step1.err_exists`.
- With a project: step machine from `.ui_state.json` (`wizard_step`, default 1).
  Header `ui.wizard.progress` (Step {n} of {total}: {title}) + `st.progress`, caption
  `ui.wizard.resumable`. Steps 2–7 render the §5.3 forms with wizard-specific submit
  labels ("Save & continue" / `ui.wizard.save_next`); Back button (`ui.common.back`)
  decrements the step without saving. Submit → save (config via `save_config`,
  codebook text via `save_codebuch` path-write, skip-if-equal) → step+1.
- Step ordering: 1 Projekt, 2 Datenquelle, 3 Segmentierung & Filter, 4 Codebuch,
  5 Modelle, 6 Reliabilität & Prüfung, 7 Auswertung & Abschluss.
- Step 7 additionally shows the summary block: project facts (importer, strategy,
  variable count, model list with active flags, sample %, zeiteinheit) and the cost
  estimate: if `db.count_segments() > 0` → `coding.estimate_cost(config, codebuch,
  n_segments)` rendered per model (`step7.cost_row`; 0.0 for price-less/local models
  with `step7.cost_note`); else `step7.cost_unavailable`. Finish button
  `step7.finish` → `ui_state_save(wizard_done=True)` → success + switch hint to
  dashboard.
- Codebook absence: until step 4 saves one, `load_codebuch_safe` returning an error is
  fine — the wizard only loads the codebook from step 4 on. Mehrfachnennung helper is
  M3 (decision 2026-07-05) — not built.

### 5.5 `kodiak/ui/dashboard.py` (agent DASHBOARD)

`def render(paths: ProjectPaths) -> None` — five workflow cards (`st.container(border=True)`),
each: status line, metrics, action. Config/codebook loaded via `state.load_*_safe`;
a load error renders `st.error` + link hint to settings and skips dependent cards.

1. **Import**: `db.count_documents()` metric; importer name or `card_import.not_configured`;
   button `card_import.run` (label switches to `card_import.rerun` when documents
   exist) → `workflow.run_import` under `st.spinner` → `card_import.result`.
2. **Segmentation**: `db.count_segments()` metric; strategy caption; button →
   `workflow.run_segment` → result + one warning line per `long_segments` entry
   (`card_segment.warn_long`).
3. **Coding**: per-coder table from `db.coding_stats_by_coder()` (llm coders; human
   listed under card 4); latest run status via `db.list_runs(limit=…)`; cost estimate
   caption (reuses step-7 keys); mock toggle `card_code.mock_toggle`; start/resume
   button (resume label when a run exists with status error/stopped or codings exist).
   Run execution: spawn `threading.Thread(target=workflow.run_code, kwargs=…)` with a
   progress callback that only mutates a plain shared dict {model: CodingProgress}
   (worker threads must not touch streamlit); store thread + dict + result-holder in
   `st.session_state`; main thread polls in a loop (`thread.is_alive()`, 0.5s sleep),
   updating one `st.progress` per model with `cli`-parity text
   (`card_code.progress`); on finish render per-model summary (`card_code.model_done`),
   `card_code.paused_hint` on pause (stderr parity), `card_code.done` otherwise.
   While a thread is alive, the card shows progress instead of the start button
   (guard against double starts). Caption `card_code.hint_resume` (interruption is
   safe, resume fills gaps — AC #3 messaging).
4. **Manual review**: human coding count + coder count from `coding_stats_by_coder`
   (type human); M3 pointer `card_review.m3_hint` with the CLI command shown in a
   `st.code` block (command text untranslated).
5. **Analysis**: button → `workflow.run_analyze` under `st.spinner` → warnings as
   `st.warning`, then per report `(title, report)`: subheader = localized title,
   caption `(Coders: {coder_group})`, table (pandas DataFrame) with columns
   variable/messniveau/alpha/CI/agreement/n — alpha `None` rendered as
   `card_analyze.alpha_undefined`; export paths listed (`card_analyze.files_written`).
   The human×LLM block title/warnings come from workflow (Niemals-list wording:
   LLM×LLM is only ever "consistency between models").

### 5.6 `kodiak/ui/settings.py` (agent DASHBOARD)

`def render(paths: ProjectPaths) -> None` — caption `ui.settings.note` (writes go to
config.yaml), then tabs 1–7 titled with the wizard step titles, each embedding the
§5.3 form with `submit_label=t("ui.common.save")`, `key_prefix="settings_"`. Saving
shows `ui.common.saved`. (The language switcher lives in the sidebar, not here.)

### 5.7 Error display

UI never shows tracebacks for `KodiakError`: `str(e)` in `st.error`. Unexpected
exceptions may propagate (Streamlit default) — they are bugs.

## 6. UI copy — binding catalog entries (EN reference / DE)

Wave-1 agent enters ALL of these verbatim. Placeholders are `str.format` names.

### 6.1 `ui.common.*`

| key | en | de |
|---|---|---|
| back | Back | Zurück |
| next | Next | Weiter |
| save | Save | Speichern |
| saved | Saved. | Gespeichert. |
| add | Add | Hinzufügen |
| remove | Remove | Entfernen |
| refresh | Refresh | Aktualisieren |
| active | Active | Aktiv |
| none_option | — none — | — keine — |
| language | Language | Sprache |
| lang_en | English | English |
| lang_de | Deutsch | Deutsch |
| error_prefix | Error: {message} | Fehler: {message} |

### 6.2 `ui.sidebar.*`

| key | en | de |
|---|---|---|
| project | Project | Projekt |
| new_project | ＋ New project… | ＋ Neues Projekt… |
| nav_dashboard | Dashboard | Dashboard |
| nav_wizard | Setup wizard | Einrichtungs-Assistent |
| nav_settings | Settings | Einstellungen |

### 6.3 `ui.landing.*`

| key | en | de |
|---|---|---|
| title | Welcome to kodiak | Willkommen bei kodiak |
| intro | kodiak codes large text corpora with several LLMs in parallel, following your codebook. Every coding is validated against literal quotes, and intercoder reliability (Krippendorff's alpha) is computed automatically. Create a project to get started. | kodiak codiert große Textkorpora mit mehreren LLMs parallel nach deinem Codebuch. Jede Codierung wird gegen wörtliche Belegstellen validiert, die Intercoder-Reliabilität (Krippendorffs Alpha) wird automatisch berechnet. Lege ein Projekt an, um zu starten. |

### 6.4 `ui.wizard.*` (top level)

| key | en | de |
|---|---|---|
| title | Setup wizard | Einrichtungs-Assistent |
| progress | Step {n} of {total}: {title} | Schritt {n} von {total}: {title} |
| resumable | You can leave the wizard at any time — progress is saved per step. | Du kannst den Assistenten jederzeit verlassen — der Fortschritt wird pro Schritt gespeichert. |
| save_next | Save & continue | Speichern & weiter |

### 6.5 `ui.wizard.step1.*` (Projekt)

| key | en | de |
|---|---|---|
| title | Project | Projekt |
| name | Project name | Projektname |
| name_help | Folder-safe name: letters, digits, hyphens, underscores. | Ordner-tauglicher Name: Buchstaben, Ziffern, Binde- und Unterstriche. |
| beschreibung | Description (optional) | Beschreibung (optional) |
| create | Create project | Projekt anlegen |
| created | Project created at {path}. | Projekt angelegt unter {path}. |
| err_invalid_name | Invalid project name: use letters, digits, hyphens or underscores. | Ungültiger Projektname: nur Buchstaben, Ziffern, Binde- oder Unterstriche. |
| err_exists | A project named {name} already exists. | Ein Projekt namens {name} existiert bereits. |

### 6.6 `ui.wizard.step2.*` (Datenquelle)

| key | en | de |
|---|---|---|
| title | Data source | Datenquelle |
| importer | Importer | Importer |
| importer_generic_csv | CSV file — one row per document | CSV-Datei — eine Zeile = ein Dokument |
| upload | Upload a file (stored in daten/eingang/) | Datei hochladen (wird in daten/eingang/ abgelegt) |
| uploaded | Saved: {name} | Gespeichert: {name} |
| files_found | Files in daten/eingang/: | Dateien in daten/eingang/: |
| no_files | No files yet. Upload one or copy it into {path}. | Noch keine Dateien. Lade eine hoch oder kopiere sie nach {path}. |
| datei | CSV file | CSV-Datei |
| mapping_header | Column mapping | Spalten-Zuordnung |
| col_id | ID column | ID-Spalte |
| col_text | Text column | Text-Spalte |
| col_datum | Date column (optional) | Datums-Spalte (optional) |
| col_meta | Metadata columns | Metadaten-Spalten |
| test_import | Test import (10 documents) | Testimport (10 Dokumente) |
| test_import_result | {n} document(s) read. Preview: | {n} Dokument(e) gelesen. Vorschau: |
| test_import_empty | No documents could be read — check file and mapping. | Keine Dokumente lesbar — Datei und Zuordnung prüfen. |

### 6.7 `ui.wizard.step3.*` (Segmentierung & Filter)

| key | en | de |
|---|---|---|
| title | Segmentation & filter | Segmentierung & Filter |
| strategie | Segmentation strategy | Segmentierungsstrategie |
| strat_ganzer_text | whole document = one segment | ganzes Dokument = ein Segment |
| strat_absaetze | split at paragraph breaks (short segments merged) | an Absatzgrenzen trennen (kurze Segmente werden gemergt) |
| strat_regex | custom split pattern (regular expression) | eigenes Trennmuster (regulärer Ausdruck) |
| strat_zusammenhaengend_v2 | merge related paragraphs — available from v2 | zusammenhängende Absätze mergen — verfügbar ab v2 |
| min_zeichen | Minimum segment length (characters) | Minimale Segmentlänge (Zeichen) |
| regex | Split pattern (regular expression) | Trennmuster (regulärer Ausdruck) |
| preview_header | Preview on one document | Vorschau an einem Dokument |
| preview_doc | Document | Dokument |
| preview_result | {n} segment(s) | {n} Segment(e) |
| preview_unavailable | Configure the data source first to preview segmentation. | Richte zuerst die Datenquelle ein, um die Segmentierung zu testen. |
| filter_header | Relevance filter (optional) | Relevanzfilter (optional) |
| filter_aktiv | Enable relevance filter | Relevanzfilter aktivieren |
| filter_info | Only segments deemed relevant are coded. The keyword pre-filter can be previewed below; LLM confirmation runs from milestone M4. When active, validation against a sample of discarded segments is mandatory (see methods documentation). | Nur als relevant eingestufte Segmente werden codiert. Der Schlagwort-Vorfilter lässt sich unten testen; die LLM-Bestätigung läuft ab Milestone M4. Bei aktivem Filter ist die Validierung über eine Stichprobe verworfener Segmente verpflichtend (siehe Methodendokumentation). |
| methode | Method | Methode |
| methode_schlagwoerter | keywords | Schlagwörter |
| methode_llm | LLM | LLM |
| methode_beides | both (keyword pre-filter, LLM confirms) | beides (Schlagwort-Vorfilter, LLM bestätigt) |
| schlagwoerter | Keywords (one per line) | Schlagwörter (eins pro Zeile) |
| filter_modell | Model for LLM confirmation (name from the models step) | Modell für die LLM-Bestätigung (Name aus dem Modelle-Schritt) |
| keyword_preview | Preview keyword hit rate | Trefferquote der Schlagwörter testen |
| keyword_result | {hits} of {total} segment(s) match at least one keyword ({pct}%). | {hits} von {total} Segment(en) enthalten mindestens ein Schlagwort ({pct} %). |

### 6.8 `ui.wizard.step4.*` (Codebuch)

| key | en | de |
|---|---|---|
| title | Codebook | Codebuch |
| tab_editor | Form editor | Formular-Editor |
| tab_yaml | YAML | YAML |
| kontext | Context for the models (background, research question, reference material) | Kontext für die Modelle (Hintergrund, Forschungsfrage, Referenzmaterial) |
| variables | Variables | Variablen |
| add_variable | Add variable | Variable hinzufügen |
| var_name | Variable name | Variablenname |
| var_typ | Type | Typ |
| var_beschreibung | Description | Beschreibung |
| categories | Categories | Kategorien |
| add_category | Add category | Kategorie hinzufügen |
| cat_wert | Value | Wert |
| cat_label | Label | Label |
| cat_farbe | Color | Farbe |
| cat_definition | Definition | Definition |
| cat_abgrenzung | Distinction rule | Abgrenzungsregel |
| beispiele_positiv | Anchor examples — positive (one per line) | Ankerbeispiele — positiv (eins pro Zeile) |
| beispiele_negativ | Negative examples with reason (one per line) | Negativbeispiele mit Begründung (eins pro Zeile) |
| quality_warning | Missing definitions, distinction rules or anchor examples: {details}. These are the quality backbone of a content-analysis codebook. | Fehlende Definitionen, Abgrenzungsregeln oder Ankerbeispiele: {details}. Sie sind das Qualitätsrückgrat eines inhaltsanalytischen Codebuchs. |
| yaml_input | codebuch.yaml content | Inhalt der codebuch.yaml |
| validate | Validate | Prüfen |
| yaml_valid | Codebook is valid: {n_vars} variable(s). | Codebuch ist gültig: {n_vars} Variable(n). |
| prompt_preview | Prompt preview | Prompt-Vorschau |
| new_version_hint | Saving a changed codebook creates a new prompt version; existing codings are kept and marked as belonging to the older version. | Das Speichern eines geänderten Codebuchs erzeugt eine neue Prompt-Version; bestehende Codierungen bleiben erhalten und gehören zur älteren Version. |

### 6.9 `ui.wizard.step5.*` (Modelle)

| key | en | de |
|---|---|---|
| title | Models | Modelle |
| intro | Add every LLM that should code your corpus. API keys are stored only in the project's .env file, never in config.yaml. | Füge jedes LLM hinzu, das dein Korpus codieren soll. API-Schlüssel werden nur in der .env-Datei des Projekts gespeichert, nie in der config.yaml. |
| configured | Configured models | Konfigurierte Modelle |
| add_header | Add model | Modell hinzufügen |
| name | Name | Name |
| provider | Provider | Provider |
| base_url | Base URL | Base-URL |
| modell_id | Model ID | Modell-ID |
| key_env | Key variable name (in .env) | Name der Schlüssel-Variable (in .env) |
| key_value | API key (written to .env) | API-Schlüssel (wird in .env geschrieben) |
| temperature | Temperature | Temperature |
| max_parallel | Max. parallel requests | Max. parallele Anfragen |
| preis_prompt | Price per 1k prompt tokens (EUR, optional) | Preis pro 1k Prompt-Tokens (EUR, optional) |
| preis_completion | Price per 1k completion tokens (EUR, optional) | Preis pro 1k Completion-Tokens (EUR, optional) |
| test | Test connection | Verbindung testen |
| test_ok | Connection OK — {model} responded. | Verbindung OK — {model} hat geantwortet. |
| test_fail | Connection failed: {message} | Verbindung fehlgeschlagen: {message} |
| warn_none | No active model configured yet. | Noch kein aktives Modell konfiguriert. |
| warn_few | Fewer than 3 active coders: alpha can be computed with 2, but is weaker to interpret. | Weniger als 3 aktive Codierer: Alpha ist mit 2 berechenbar, aber schwächer interpretierbar. |
| ollama_hint | Ollama runs locally and needs no key. Start it with: ollama serve | Ollama läuft lokal und braucht keinen Schlüssel. Starten mit: ollama serve |

### 6.10 `ui.wizard.step6.*` (Reliabilität & Prüfung)

| key | en | de |
|---|---|---|
| title | Reliability & review | Reliabilität & Prüfung |
| stichprobe | Random sample size (% of segments) | Zufallsstichprobe (% der Segmente) |
| dissens | Include disagreement cases (diagnostic only, reported separately) | Dissens-Fälle einschließen (nur diagnostisch, getrennt ausgewiesen) |
| blind | Blind review (model labels hidden) | Blindprüfung (Modell-Labels verborgen) |
| wiederholungen | Repetitions per model (k>1 measures intra-coder consistency) | Wiederholungen pro Modell (k>1 misst die Intra-Coder-Konsistenz) |

### 6.11 `ui.wizard.step7.*` (Auswertung & Abschluss)

| key | en | de |
|---|---|---|
| title | Analysis | Auswertung |
| zeiteinheit | Time unit | Zeiteinheit |
| zeiteinheit_help | Optional. "none" is fully supported — coding and reliability never require dates. | Optional. „keine" wird vollständig unterstützt — Codierung und Reliabilität erfordern nie Datumsangaben. |
| ze_keine | none | keine |
| ze_woche | week | Woche |
| ze_monat | month | Monat |
| ze_quartal | quarter | Quartal |
| ze_jahr | year | Jahr |
| datumsfeld | Date field | Datumsfeld |
| extern_header | External time series (CSV with columns: date, value) | Externe Zeitreihen (CSV mit Spalten: Datum, Wert) |
| extern_upload | Upload CSV (stored in daten/extern/) | CSV hochladen (wird in daten/extern/ abgelegt) |
| extern_name | Series name | Name der Reihe |
| extern_note | Merged into the analysis from milestone M4. | Wird ab Milestone M4 in die Auswertung gemergt. |
| summary | Summary | Zusammenfassung |
| cost_header | Estimated cost per model | Geschätzte Kosten pro Modell |
| cost_row | {model}: ~{eur} EUR | {model}: ~{eur} EUR |
| cost_note | Models without configured prices are estimated at 0 EUR (local models cost nothing). | Modelle ohne hinterlegte Preise werden mit 0 EUR geschätzt (lokale Modelle kosten nichts). |
| cost_unavailable | The cost estimate appears once documents are imported and segmented. | Die Kostenschätzung erscheint, sobald Dokumente importiert und segmentiert sind. |
| finish | Project ready | Projekt startklar |
| finished | Setup complete — continue on the dashboard. | Einrichtung abgeschlossen — weiter geht es im Dashboard. |

### 6.12 `ui.dashboard.*`

| key | en | de |
|---|---|---|
| title | Dashboard | Dashboard |
| card_import.title | 1 · Import | 1 · Import |
| card_import.docs | {n} document(s) | {n} Dokument(e) |
| card_import.importer | Importer: {name} | Importer: {name} |
| card_import.not_configured | No data source configured — complete the wizard's data source step. | Keine Datenquelle konfiguriert — richte den Datenquelle-Schritt im Assistenten ein. |
| card_import.run | Run import | Import starten |
| card_import.rerun | Re-import (duplicates are skipped) | Erneut importieren (Duplikate werden übersprungen) |
| card_import.result | {n_new} new / {n_skip} skipped (dedup). | {n_new} neu / {n_skip} übersprungen (Dedup). |
| card_segment.title | 2 · Segmentation | 2 · Segmentierung |
| card_segment.segments | {n} segment(s) | {n} Segment(e) |
| card_segment.strategie | Strategy: {name} | Strategie: {name} |
| card_segment.run | Segment new documents | Neue Dokumente segmentieren |
| card_segment.result | {n} segment(s) created from {m} document(s). | {n} Segment(e) aus {m} Dokument(en) erstellt. |
| card_segment.warn_long | Document {doc}: very long segment(s) at position {positions} — consider a smaller segmentation unit. | Dokument {doc}: sehr lange(s) Segment(e) an Position {positions} — eventuell kleinere Einheit wählen. |
| card_code.title | 3 · Coding | 3 · Codierung |
| card_code.no_models | No active models — configure them in the settings. | Keine aktiven Modelle — konfiguriere sie in den Einstellungen. |
| card_code.no_segments | No segments yet — run import and segmentation first. | Noch keine Segmente — führe zuerst Import und Segmentierung aus. |
| card_code.start | Start coding | Codierung starten |
| card_code.resume | Resume coding | Codierung fortsetzen |
| card_code.mock_toggle | Test run with mock model (offline; coded as "<name> (mock)") | Testlauf mit Mock-Modell (offline; codiert als „<name> (mock)") |
| card_code.progress | Model {model}: {done}/{total} (ok {ok}, invalid {invalid}) | Modell {model}: {done}/{total} (ok {ok}, invalid {invalid}) |
| card_code.model_done | Model {model}: {ok} valid, {invalid} invalid, {calls} calls, {tokens} tokens, {eur} EUR. | Modell {model}: {ok} gültig, {invalid} ungültig, {calls} Aufrufe, {tokens} Tokens, {eur} EUR. |
| card_code.done | Coding finished. | Codierung abgeschlossen. |
| card_code.paused_hint | Model {model} paused: {message} — resuming fills the gaps; nothing is coded twice. | Modell {model} pausiert: {message} — beim Fortsetzen werden die Lücken gefüllt; nichts wird doppelt codiert. |
| card_code.hint_resume | Runs can be interrupted at any time — stored codings are kept and the run resumes where it left off. | Läufe können jederzeit unterbrochen werden — gespeicherte Codierungen bleiben erhalten, der Lauf setzt an derselben Stelle fort. |
| card_code.running | Coding is running… | Codierung läuft… |
| card_code.col_valid | Valid | Gültig |
| card_code.col_invalid | Invalid | Ungültig |
| card_code.last_run | Last run ({coder}): {status} | Letzter Lauf ({coder}): {status} |
| card_review.title | 4 · Manual review | 4 · Manuelle Prüfung |
| card_review.status | {n} human coding(s) by {m} coder(s). | {n} menschliche Codierung(en) von {m} Codierer(n). |
| card_review.m3_hint | The guided blind-coding view arrives in milestone M3. Until then, use the CLI: | Die geführte Blindcodierungs-Ansicht folgt in Milestone M3. Bis dahin per CLI: |
| card_analyze.title | 5 · Analysis | 5 · Auswertung |
| card_analyze.run | Run analysis | Auswertung starten |
| card_analyze.done | Analysis finished — files written: | Auswertung abgeschlossen — geschriebene Dateien: |
| card_analyze.coders | Coders: {coder_group} | Codierer: {coder_group} |
| card_analyze.alpha_undefined | n/a (too few overlapping codings) | n/v (zu wenige übereinstimmende Codierungen) |
| card_analyze.col_variable | Variable | Variable |
| card_analyze.col_messniveau | Level | Messniveau |
| card_analyze.col_alpha | Alpha | Alpha |
| card_analyze.col_ci | 95% CI | 95%-KI |
| card_analyze.col_agreement | Agreement | Übereinstimmung |
| card_analyze.col_n | n segments | n Segmente |
| card_analyze.col_coders | Coders | Codierer |

### 6.13 `ui.settings.*` / `ui.error.*`

| key | en | de |
|---|---|---|
| ui.settings.title | Settings | Einstellungen |
| ui.settings.note | Changes are written to config.yaml. | Änderungen werden in die config.yaml geschrieben. |
| ui.error.project_load | Could not load project: {message} | Projekt konnte nicht geladen werden: {message} |
| ui.error.config_invalid | config.yaml is invalid: {message} | Die config.yaml ist ungültig: {message} |
| ui.error.codebuch_invalid | codebuch.yaml is invalid: {message} | Die codebuch.yaml ist ungültig: {message} |

### 6.14 Shared workflow/report titles (used by CLI and dashboard)

Existing M1 report titles/warnings migrate under `cli.analyze.*` (appendix §10) and are
reused by `workflow.run_analyze` — one key per title/warning, no duplicates. The
guards from §2.2 use `error.config.importer_missing` ("No data source configured —
set the 'import' section in config.yaml or use the setup wizard." / "Keine Datenquelle
konfiguriert — Abschnitt 'import' in der config.yaml setzen oder den
Einrichtungs-Assistenten nutzen.") and `error.config.no_active_models` ("No active
models configured — add models in config.yaml or the setup wizard." / "Keine aktiven
Modelle konfiguriert — Modelle in der config.yaml oder im Einrichtungs-Assistenten
hinzufügen.").

## 7. Test plan per module

- **tests/test_i18n.py** (Wave 1): every catalog entry has non-empty `en` AND `de`;
  placeholder sets identical between en/de per key (regex `\{(\w+)\}`); unknown key →
  `⟪key⟫`; entry missing `de` → EN fallback under `set_language("de")` (use an
  injected temp entry); `set_language` invalid value → default en; `get_language`
  round-trip; formatting with params.
- **tests/test_config.py** (CONFIG): existing tests converted to EN assertions;
  `sprache` default en / accepts de / rejects other; config without `import`/`modelle`
  loads; round-trip `config_from_yaml(dump_config_yaml(c)) == c` for a maximal config
  (all sections) and for the example config; same for codebuch; `save_config` +
  `load_config` file round-trip; `init_project` creates the full tree, is idempotent
  on empty dirs, raises on existing config.yaml; `*_from_yaml` error messages EN by
  default and DE after `set_language("de")` (one focused test).
- **tests/test_workflow.py** (CLI agent): on a tmp project with the examples fixtures:
  `run_import` (counts + dedup on re-run), `run_segment`, `run_code(force_mock=True)`
  (stats keys, prompt_version created, resume = second call codes 0),
  `run_analyze` (reports non-empty, files written, fallback flag false, warnings list
  behavior with/without human codings), guard errors for missing importer / no active
  models.
- **tests/test_integration.py** (CLI agent): update all German assertions to EN or
  `t()`-derived; the hardcoded provider-error fixture string switches to
  `t("error.coding.ollama_unreachable", ...)`-rendered text; add one end-to-end test
  with `sprache: de` in the config asserting a German output line (AC #13); exit-code
  behavior unchanged.
- **tests/test_coding.py** (CODING): existing German asserts on *validation reasons*
  stay German (not migrated); asserts on SchluesselFehlt/provider errors switch to EN;
  new `test_connection` tests: mock → (True, "mock"); missing key → (False, msg
  contains var name), no exception; monkeypatched LiteLLMProvider success → True with
  reply; raising → False with hint.
- **tests/test_db.py** (DATA): new helpers — counts with/without filters; `list_runs`
  ordering + join columns; `coding_stats_by_coder` aggregation against hand-inserted
  rows.
- **tests/test_segmenter.py / test_export.py / test_reliability.py /
  test_importers_base.py / test_generic_csv.py** (DATA): assertion-language updates
  only (EN default), plus keep raw-ValueError tests in reliability untouched.
- **tests/test_ui_state.py** (FOUNDATION): pure-python parts without AppTest —
  `list_projects` on tmp tree; `ui_state` round-trip + corrupt file → {};
  `write_env_key` create/replace/append + os.environ side effect; `apply_language`
  precedence.
- **tests/test_ui_wizard.py** (WIZARD): `AppTest.from_function` drivers
  (default_timeout ≥ 10): landing renders + creating a project produces tree/config
  and advances; invalid name shows error; step 2 with example CSV maps columns and
  test-import previews 10 docs; step 5 add-model warns below 3 active coders;
  language switch to de renders a known German label.
- **tests/test_ui_dashboard.py** (DASHBOARD): with a prepared tmp project (config +
  codebuch + imported/segmented examples data): cards render with counts; mock coding
  run via the card completes and writes codings (poll loop exercised); analysis card
  produces files and renders an alpha table; settings tab save writes config.yaml.
- **tests/test_app.py** (Wave 4, INTEGRATION agent): `AppTest.from_file("app.py")`
  boots without exceptions with no project (landing) and with a prepared project
  (dashboard default when wizard_done).

## 8. Waves & file ownership (disjoint per agent)

| Wave | Agent | Owns (exclusive) |
|---|---|---|
| 1 | I18N | `kodiak/i18n.py`, `tests/test_i18n.py`, appendix §10 of this file |
| 2 | CONFIG | `kodiak/config.py`, `tests/test_config.py`, `examples/beispiel_config.yaml` |
| 2 | CLI | `kodiak/workflow.py` (new), `kodiak/cli.py`, `tests/test_workflow.py` (new), `tests/test_integration.py`, `tests/conftest.py` |
| 2 | CODING | `kodiak/coding.py`, `tests/test_coding.py` |
| 2 | DATA | `kodiak/db.py`, `kodiak/segmenter.py`, `kodiak/export.py`, `kodiak/reliability.py`, `kodiak/importers/base.py`, `kodiak/importers/generic_csv.py`, `tests/test_db.py`, `tests/test_segmenter.py`, `tests/test_export.py`, `tests/test_reliability.py`, `tests/test_importers_base.py`, `tests/test_generic_csv.py` |
| 3 | FOUNDATION | `app.py`, `kodiak/ui/__init__.py`, `kodiak/ui/state.py`, `tests/test_ui_state.py`, `tests/test_scaffold.py` (if touched) |
| 3 | WIZARD | `kodiak/ui/forms.py`, `kodiak/ui/wizard.py`, `tests/test_ui_wizard.py` |
| 3 | DASHBOARD | `kodiak/ui/dashboard.py`, `kodiak/ui/settings.py`, `tests/test_ui_dashboard.py` |
| 4 | INTEGRATION | `tests/test_app.py`; full `pytest`, CLI e2e mock run on `examples/`, headless `streamlit run` check |

Wave gates: after each wave the orchestrator reviews all diffs against this contract,
a subagent runs `pytest` (wave 2+: full suite must pass; wave 1: i18n + still-green M1
suite), failures go back to the owning agent. `tests/test_prompts.py` is owned by
nobody in M2 (prompt layer untouched) — any agent breaking it must revert its cause.

## 9. Scope & design decisions (to be logged in ENTSCHEIDUNGEN.md at completion)

1. `import`/`modelle` relaxed to optional/empty with consumer guards (wizard-resumable
   configs; friendlier errors than pydantic's).
2. Plan-§6.1 fields not yet consumed (`stichprobe_min_n`, `gefiltert_*`, `stabilitaet`)
   deliberately stay unaccepted until M3/M5 wire them.
3. New module `kodiak/workflow.py`: CLI and UI share one orchestration layer; `cmd_*`
   are thin adapters.
4. i18n: single-file catalog; raise-time localization; prompt layer and
   `codings.error` reasons excluded (prompt-language and hash stability); data/schema
   vocabulary stays German (v1 policy); `KODIAK_SPRACHE` env var sets the pre-config
   CLI language (help texts).
5. UI coding runs in a background thread with a polled progress dict (Streamlit
   worker-thread constraint); interruption is safe by design (resume via UNIQUE).
6. Wizard progress in `<project>/.ui_state.json` (UI-only state, not in the DB).
7. Settings page reuses the wizard forms (`kodiak/ui/forms.py`).
8. Cost estimate in wizard step 7 uses the existing M1 `estimate_cost` (M5 refines).
9. Review card in M2 = status + CLI pointer (blind-coding UI is M3).
10. Mehrfachnennung helper deferred to M3 (decision 2026-07-05).

## 10. Appendix: migrated M1 string keys (generated by Wave-1 agent, orchestrator-reviewed)

The catalog below lists every M1 string migrated into `kodiak/i18n.py` (group b). German texts are verbatim from M1; English is the reference translation. 91 keys total (90 migrated M1 strings + `error.project.exists`, new in M2 for `init_project`).

| key | en | de | source (module:line) |
|---|---|---|---|
| `cli.init.created` | Project created at: {root} | Projekt angelegt unter: {root} | cli.py:156 |
| `cli.init.templates_copied` | Templates copied: {names} | Vorlagen kopiert: {names} | cli.py:158 |
| `cli.init.next_steps` | Next steps: adjust config.yaml and codebuch.yaml, put your data into {eingang}, then run 'import'. | Nächste Schritte: config.yaml und codebuch.yaml anpassen, Daten nach {eingang} legen, dann 'import' ausführen. | cli.py:160 |
| `cli.import.result` | {n_new} new / {n_skip} skipped (dedup). | {n_new} neu / {n_skip} übersprungen (dedup). | cli.py:195 |
| `cli.segment.warn_long` | Warning: document {source_id} has very long segments (position {positions}); consider a smaller unit. | Warnung: Dokument {source_id} hat sehr lange Segmente (Position {positions}); eventuell kleinere Einheit wählen. | cli.py:225 |
| `cli.segment.result` | {n_segments} segment(s) created from {n_docs} document(s). | {n_segments} Segmente aus {n_docs} Dokument(en) erstellt. | cli.py:236 |
| `cli.code.progress` | Model {modell}: {done}/{total} (ok {ok}, invalid {invalid}) | Modell {modell}: {done}/{total} (ok {ok}, invalid {invalid}) | cli.py:248 |
| `cli.code.model_done` | Model {name}: {n_ok} valid, {n_invalid} invalid, {n_calls} calls, {tokens} tokens, {kosten} EUR. | Modell {name}: {n_ok} gültig, {n_invalid} ungültig, {n_calls} Aufrufe, {tokens} Tokens, {kosten} EUR. | cli.py:289 |
| `cli.code.connection_failed` | Connection to the provider failed. | Verbindung zum Anbieter fehlgeschlagen. | cli.py:295 |
| `cli.code.paused` | Model {name}: run paused after {n} failed calls. {fehler}  After fixing the issue, run 'code' again — already coded segments are skipped. | Modell {name}: Lauf pausiert nach {n} fehlgeschlagenen Aufrufen. {fehler}  Nach Behebung 'code' erneut ausführen — bereits codierte Segmente werden übersprungen. | cli.py:296 |
| `cli.review.no_codings` | There are no codings yet. Please run 'code' first before importing a check list. | Es liegen noch keine Codierungen vor. Bitte zuerst 'code' ausführen, bevor eine Prüfliste importiert wird. | cli.py:456 |
| `cli.review.pruefliste_not_found` | Check list not found: {import_datei}. | Prüfliste nicht gefunden: {import_datei}. | cli.py:461 |
| `cli.review.missing_column` | Check list invalid: column 'segment_id' is missing. | Prüfliste ungültig: Spalte 'segment_id' fehlt. | cli.py:467 |
| `cli.review.invalid_segment_id` | Check list (row {i}): invalid segment_id '{seg_raw}'. Nothing was imported. | Prüfliste (Zeile {i}): ungültige segment_id '{seg_raw}'. Es wurde nichts importiert. | cli.py:484 |
| `cli.review.segment_missing` | Check list (row {i}): segment {segment_id} does not exist in the project database. Nothing was imported. | Prüfliste (Zeile {i}): Segment {segment_id} existiert nicht in der Projektdatenbank. Es wurde nichts importiert. | cli.py:489 |
| `cli.review.value_not_allowed` | Check list (row {i}): value '{value}' for variable '{v}' (segment {segment_id}) is not allowed. Allowed: {allowed}. Nothing was imported. | Prüfliste (Zeile {i}): Wert '{value}' für Variable '{v}' (Segment {segment_id}) ist nicht erlaubt. Erlaubt: {allowed}. Es wurde nichts importiert. | cli.py:503 |
| `cli.review.imported_with_skipped` | {n_written} manual coding(s) imported, {n_skipped} skipped (already present — overwrite with --ersetzen). | {n_written} manuelle Codierung(en) importiert, {n_skipped} übersprungen (bereits vorhanden — mit --ersetzen überschreiben). | cli.py:579 |
| `cli.review.imported` | {n_written} manual coding(s) imported. | {n_written} manuelle Codierung(en) importiert. | cli.py:584 |
| `cli.review.pruefliste_written` | Check list written: {out_path} | Prüfliste geschrieben: {out_path} | cli.py:587 |
| `cli.review.invalid_stratum` | Check list (row {i}, segment {sid}): invalid stratum value '{stratum}'. Only 'zufall' and 'dissens' are allowed. | Prüfliste (Zeile {i}, Segment {sid}): ungültiger Stratum-Wert '{stratum}'. Erlaubt sind nur 'zufall' und 'dissens'. | cli.py:627 |
| `cli.analyze.report_title` | {title} (coders: {coder_group}): | {title} (Codierer: {coder_group}): | cli.py:668 |
| `cli.analyze.alpha_undefined` | n/a (too few overlapping codings) | n/v (zu wenige übereinstimmende Codierungen) | cli.py:671 |
| `cli.analyze.ci_suffix` |  [95% CI {ci_low}–{ci_high}] |  [95%-KI {ci_low}–{ci_high}] | cli.py:675 |
| `cli.analyze.report_line` |   {name} ({messniveau}): alpha = {alpha_txt}; n={n_units} units, {n_coders} coders. |   {name} ({messniveau}): alpha = {alpha_txt}; n={n_units} Einheiten, {n_coders} Codierer. | cli.py:678 |
| `cli.analyze.no_codings` | No codings yet. Please run 'code' first. | Noch keine Codierungen vorhanden. Bitte zuerst 'code' ausführen. | cli.py:695 |
| `cli.analyze.warn_old_version` | Warning: there are no codings for the current codebook version yet; the most recently coded version is analyzed. If needed, run 'code' with the current codebook first. | Warnung: Für die aktuelle Codebuch-Version liegen noch keine Codierungen vor; ausgewertet wird die zuletzt codierte Version. Bei Bedarf zuerst 'code' mit dem aktuellen Codebuch ausführen. | cli.py:700 |
| `cli.analyze.title_random_sample` | Random sample | Zufallsstichprobe | cli.py:715 |
| `cli.analyze.title_full_corpus` | whole corpus (full coding) | gesamter Korpus (Vollcodierung) | cli.py:717 |
| `cli.analyze.title_reportable_llm` | Reportable ({llm_label}, LLM only) | Berichtbar ({llm_label}, nur LLM) | cli.py:727 |
| `cli.analyze.title_diagnostic` | Diagnostic (incl. disagreement cases, LLM only) | Diagnostisch (inkl. Dissens-Fälle, nur LLM) | cli.py:742 |
| `cli.analyze.warn_human_old_version` | Warning: manual codings exist only for an earlier codebook version. Please re-import the check list under the current codebook version; human-LLM reliability is skipped. | Warnung: Manuelle Codierungen liegen nur für eine frühere Codebuch-Version vor. Bitte die Prüfliste unter der aktuellen Codebuch-Version erneut importieren; die Mensch-LLM-Reliabilität wird übersprungen. | cli.py:758 |
| `cli.analyze.warn_no_random_sample` | Warning: no random-sample codings present — human-LLM reliability is not reported as reportable. | Warnung: Keine Zufallsstichproben-Codierungen vorhanden — die Mensch-LLM-Reliabilität wird nicht als berichtbar ausgewiesen. | cli.py:768 |
| `cli.analyze.title_reportable_human` | Reportable (human vs. LLM) | Berichtbar (Mensch vs. LLM) | cli.py:783 |
| `cli.analyze.exports_written` | Exports written: | Exporte geschrieben: | cli.py:802 |
| `cli.args.projekt` | Project name (under ./projekte/<name>) or path to the project folder. | Projektname (unter ./projekte/<name>) oder Pfad zum Projektordner. | cli.py:817 |
| `cli.args.config` | Alternative path to config.yaml. | Abweichender Pfad zur config.yaml. | cli.py:819 |
| `cli.args.codebuch` | Alternative path to codebuch.yaml. | Abweichender Pfad zur codebuch.yaml. | cli.py:820 |
| `cli.args.db` | Alternative path to the project database. | Abweichender Pfad zur Projektdatenbank. | cli.py:821 |
| `cli.args.ergebnisse` | Alternative output folder for results. | Abweichender Ausgabeordner für Ergebnisse. | cli.py:823 |
| `cli.args.desc` | kodiak – local LLM-assisted qualitative mass analysis. | kodiak – lokale LLM-gestützte qualitative Massenanalyse. | cli.py:831 (M2: "(M1-CLI)" suffix dropped) |
| `cli.args.metavar_befehl` | command | befehl | cli.py:835 |
| `cli.args.init` | Create a new project directory with templates. | Neues Projektverzeichnis mit Vorlagen anlegen. | cli.py:838 |
| `cli.args.init_name` | Project name (under ./projekte/<name>) or target path. | Projektname (unter ./projekte/<name>) oder Zielpfad. | cli.py:841 |
| `cli.args.import` | Import documents according to the config. | Dokumente gemäß Config importieren. | cli.py:845 |
| `cli.args.segment` | Split documents into segments. | Dokumente in Segmente aufteilen. | cli.py:849 |
| `cli.args.code` | Code segments with the models. | Segmente durch die Modelle codieren. | cli.py:853 |
| `cli.args.mock` | Replace all models with the deterministic mock (offline). | Alle Modelle durch den deterministischen Mock ersetzen (offline). | cli.py:856 |
| `cli.args.review` | Create a check list or import a completed one. | Prüfliste erzeugen oder ausgefüllt importieren. | cli.py:863 |
| `cli.args.import_datei` | Import a completed check list (CSV) as human coding. | Ausgefüllte Prüfliste (CSV) als menschliche Codierung importieren. | cli.py:866 |
| `cli.args.codierer` | Name of the human coder (overrides the CSV column). | Name des menschlichen Codierers (überschreibt die CSV-Spalte). | cli.py:872 |
| `cli.args.ersetzen` | On import, overwrite existing manual codings with the values from the check list (instead of skipping them). | Beim Import vorhandene manuelle Codierungen mit den Werten aus der Prüfliste überschreiben (statt sie zu überspringen). | cli.py:876 |
| `cli.args.analyze` | Compute reliability and export datasets. | Reliabilität berechnen und Datensätze exportieren. | cli.py:883 |
| `error.common.none` | (none) | (keine) | config.py:233 / importers/base.py:74 |
| `error.config.regex_missing` | segmentierung.strategie == 'regex' requires a split pattern in the field 'regex'. | segmentierung.strategie == 'regex' erfordert ein Trennmuster im Feld 'regex'. | config.py:67 |
| `error.config.modell_id_required` | Model '{name}': field 'modell_id' is required (except for provider 'mock'). | Modell '{name}': Feld 'modell_id' ist erforderlich (außer bei provider 'mock'). | config.py:99 |
| `error.config.wiederholungen_min` | codierung.wiederholungen must be at least 1. | codierung.wiederholungen muss mindestens 1 sein. | config.py:115 |
| `error.config.ordinal_int` | Variable '{name}': ordinal variable requires an integer as 'wert' (category '{label}' has '{wert}'). | Variable '{name}': ordinal-Variable erfordert eine ganze Zahl als 'wert' (Kategorie '{label}' hat '{wert}'). | config.py:204 |
| `error.config.unknown_variable` | Unknown variable '{name}'. Known variables: {bekannt}. | Unbekannte Variable '{name}'. Bekannte Variablen: {bekannt}. | config.py:234 |
| `error.config.required_field_missing` | Required field '{field}' is missing. | Pflichtfeld '{field}' fehlt. | config.py:268 |
| `error.config.the_configuration` | the configuration | der Konfiguration | config.py:271 |
| `error.config.unknown_field` | Unknown field '{field}' in {parent}. | Unbekanntes Feld '{field}' in {parent}. | config.py:272 |
| `error.config.invalid_value_allowed` | Invalid value for {path} – allowed: {expected}. | Ungültiger Wert für {path} – erlaubt: {expected}. | config.py:277 |
| `error.config.invalid_value` | Invalid value for {path}. | Ungültiger Wert für {path}. | config.py:281 / 289 |
| `error.config.invalid_value_short` | Invalid value | Ungültiger Wert | config.py:291 |
| `error.config.error_in_file` | Error in {dateiname}:  | Fehler in {dateiname}:  | config.py:294 |
| `error.config.file_not_found` | File not found: {path}. | Datei nicht gefunden: {path}. | config.py:305 |
| `error.config.file_unreadable` | File '{path}' could not be read: {exc}. | Datei '{path}' konnte nicht gelesen werden: {exc}. | config.py:307 |
| `error.config.invalid_yaml` | File '{name}' does not contain valid YAML: {exc}. | Datei '{name}' enthält kein gültiges YAML: {exc}. | config.py:316 |
| `error.config.not_a_mapping` | Error in {name}: file must contain a YAML mapping. | Fehler in {name}: Datei muss ein YAML-Mapping enthalten. | config.py:324 / 337 |
| `error.config.data_file_not_found` | Data file '{raw}' not found. Searched in: {cand0} and {cand1}. | Datendatei '{raw}' nicht gefunden. Gesucht in: {cand0} und {cand1}. | config.py:412 |
| `error.project.exists` | A project already exists at {path}. | Unter {path} existiert bereits ein Projekt. | config.py init_project (M2) |
| `error.db.document_not_found` | Document with id {document_id} not found. | Dokument mit id {document_id} nicht gefunden. | db.py:182 |
| `error.db.segment_not_found` | Segment with id {segment_id} not found. | Segment mit id {segment_id} nicht gefunden. | db.py:226 |
| `error.db.coder_not_found` | Coder with id {coder_id} not found. | Codierer mit id {coder_id} nicht gefunden. | db.py:356 |
| `error.coding.key_missing` | API key missing: environment variable '{key_env}' is not set. Please store the key in the .env file or the environment. | API-Schlüssel fehlt: Umgebungsvariable '{key_env}' ist nicht gesetzt. Bitte den Schlüssel in der .env-Datei oder der Umgebung hinterlegen. | coding.py:493 |
| `error.coding.ollama_unreachable` | Connection to Ollama failed. Is the Ollama service running? Start it with 'ollama serve'. Details: {exc} | Verbindung zu Ollama fehlgeschlagen. Läuft der Ollama-Dienst? Starten mit 'ollama serve'. Details: {exc} | coding.py:618 |
| `error.coding.llm_call_failed` | LLM call failed: {exc} | LLM-Aufruf fehlgeschlagen: {exc} | coding.py:623 |
| `error.segmenter.regex_required` | The 'regex' strategy requires a split pattern (regex). | Für die Strategie 'regex' muss ein Trennmuster (regex) angegeben werden. | segmenter.py:83 |
| `error.segmenter.zusammenhaengend_v2` | Strategy 'zusammenhaengend' is available from v2 on. | Strategie 'zusammenhaengend' erst ab v2 verfügbar. | segmenter.py:88 |
| `error.segmenter.unknown_strategy` | Unknown segmentation strategy '{strategie}' – allowed: ganzer_text, absaetze, regex, zusammenhaengend. | Unbekannte Segmentierungsstrategie '{strategie}' – erlaubt: ganzer_text, absaetze, regex, zusammenhaengend. | segmenter.py:91 |
| `error.segmenter.invalid_regex` | Invalid split pattern (regex): {exc} | Ungültiges Trennmuster (regex): {exc} | segmenter.py:161 |
| `error.importers.unknown_importer` | Unknown importer '{name}'. Available importers: {verfuegbar}. | Unbekannter Importer '{name}'. Verfügbare Importer: {verfuegbar}. | importers/base.py:75 |
| `error.generic_csv.params_mapping` | generic_csv: 'params' must be a mapping with 'datei' and 'spalten'. | generic_csv: 'params' muss ein Mapping mit 'datei' und 'spalten' sein. | importers/generic_csv.py:56 |
| `error.generic_csv.datei_required` | generic_csv: required field 'datei' (path to the CSV file) is missing or invalid. | generic_csv: Pflichtfeld 'datei' (Pfad zur CSV-Datei) fehlt oder ist ungültig. | importers/generic_csv.py:61 |
| `error.generic_csv.spalten_required` | generic_csv: required field 'spalten' (column mapping) is missing or is not a mapping. | generic_csv: Pflichtfeld 'spalten' (Spaltenzuordnung) fehlt oder ist kein Mapping. | importers/generic_csv.py:66 |
| `error.generic_csv.spalte_required` | generic_csv: column mapping 'spalten.{pflicht}' is required and must be a column name. | generic_csv: Spaltenzuordnung 'spalten.{pflicht}' ist erforderlich und muss ein Spaltenname sein. | importers/generic_csv.py:72 |
| `error.generic_csv.datum_column` | generic_csv: 'spalten.datum' must be a column name (string) or omitted. | generic_csv: 'spalten.datum' muss ein Spaltenname (String) oder weggelassen sein. | importers/generic_csv.py:78 |
| `error.generic_csv.meta_list` | generic_csv: 'spalten.meta' must be a list of column names. | generic_csv: 'spalten.meta' muss eine Liste von Spaltennamen sein. | importers/generic_csv.py:85 |
| `error.generic_csv.file_not_found` | generic_csv: CSV file not found: {path}. | generic_csv: CSV-Datei nicht gefunden: {path}. | importers/generic_csv.py:108 |
| `error.generic_csv.file_unreadable` | generic_csv: CSV file '{path}' could not be read: {exc}. | generic_csv: CSV-Datei '{path}' konnte nicht gelesen werden: {exc}. | importers/generic_csv.py:110 |
| `error.generic_csv.columns_missing` | generic_csv: column(s) {cols} missing in '{path}'. Existing columns: {vorhanden}. | generic_csv: Spalte(n) {cols} fehlen in '{path}'. Vorhandene Spalten: {vorhanden}. | importers/generic_csv.py:121 |
