# kodiak — Milestone M4 Implementation Design

Scope (plan §13.4): **bundestag_opendata importer** (§8.1), **relevance filter incl.
mandatory validation** (§8.3: stratum `gefiltert`, false-negative estimate),
**time aggregation + external series** (§8.7), **extended methods report** (§9),
**reproducibility logging** (seed / Ollama digest, §8.4) plus the §9 full-archival
requirement (`ergebnisse/log/`: raw-response JSONL per run, config/codebook
snapshots) — needed for acceptance criterion #2 ("all outputs from §8.8").

M1_CONTRACT §0 and §6, M2_CONTRACT §0, M3_CONTRACT §0 and §12 remain binding.
Frozen public signatures from earlier contracts may only be extended by **additive
keyword parameters with defaults**.

---

## 0. Cross-cutting conventions (every agent must honor; extends M1 §0 / M3 §0)

- **New schema/data vocabulary (NOT i18n, stays German, exact strings):**
  - `segments.relevance_source` values: `schlagwort` | `llm` | `llm_fehler`
  - reserved coding variable: `_relevanz` (constant `RELEVANZ_VARIABLE` in
    `kodiak/config.py`; values stored as `"1"` = relevant, `"0"` = not relevant)
  - pruefliste stratum values now: `zufall` | `dissens` | `gefiltert`
  - pruefliste CSV gains one column `_relevanz` (always present, positioned after
    the variable columns, before `codierer`)
  - `reliabilitaet.json` new top-level key: `filter_validierung`
  - new output files: `zeitreihe.csv`, `methodenbericht.md`,
    `log/lauf_<run_id>.jsonl`, `log/filter_<UTC-Zeitstempel>.jsonl`,
    `log/config_<UTC-Zeitstempel>.yaml`, `log/codebuch_<UTC-Zeitstempel>.yaml`
    (timestamp format `YYYYMMDDTHHMMSSZ`, one pair per `run_code`/`run_filter`
    invocation)
- **All user-facing strings** via `kodiak/i18n.py`; the complete set of new keys
  with binding EN/DE texts is §9 of this contract. Do not invent keys or texts.
  Reuse existing keys (`ui.common.*`, `cli.args.mock`, `report.fn_hinweis`, …)
  where §9 says so.
- **Numbers in reports/messages** are preformatted in Python with point decimals
  (`f"{x:.2f}"`, percentages `f"{x:.1f} %"`) and passed as strings into `t(...)`.
- **Model-facing prompt text** (the relevance-filter yes/no prompt) is a German
  module constant like `prompts.SYSTEM_TEMPLATE` — deliberately NOT i18n.
- **No DB schema change.** `segments.relevant`/`relevance_source` already exist;
  everything else uses existing tables/JSON columns. No migration note needed
  beyond the decision-log entries listed in §6.
- **Fail-open principle for the filter:** an LLM answer that stays invalid after
  one retry marks the segment `relevant=1, relevance_source='llm_fehler'` — a
  false positive costs coding tokens; a silent false negative loses data.
- Dates remain `str | None` ISO end-to-end; `pathlib` everywhere; nothing
  project-specific hardcoded (no party names, no scales — the Bundestag importer
  gets Fraktion etc. exclusively from `params`).

---

## 1. Module contracts

### 1.1 `kodiak/config.py` (Wave 1, Agent A — additive only)

```python
# module-level constant (imported by relevance, workflow, export, ui.review, reports)
RELEVANZ_VARIABLE = "_relevanz"

class PruefungConfig(BaseModel):
    # existing fields unchanged, plus:
    gefiltert_prozent: float = 5.0     # % of discarded segments sampled (plan §8.3)
    gefiltert_min_n: int = 30          # minimum discarded-sample size
    # model_validator: gefiltert_prozent in [0, 100] -> t("error.config.gefiltert_prozent")
    #                  gefiltert_min_n >= 0          -> t("error.config.gefiltert_min_n")

class ModellConfig(BaseModel):
    # existing fields unchanged, plus:
    seed: int | None = 42              # None disables; passed to providers via drop_params
```

- `Variable` (codebook) gets a validator: names must not start with `_` →
  `raise ValueError(t("error.config.variable_name_reserved", name=...))`.
- `RelevanzfilterConfig` stays **lenient** (wizard-resumable configs must load);
  consistency is enforced at runtime by `relevance.validate_filter_config` (1.4).

### 1.2 `kodiak/db.py` (Wave 1, Agent A — additive only)

```python
def set_relevance(self, *, segment_id: int, relevant: bool, source: str) -> None
    # UPDATE segments SET relevant=?, relevance_source=? WHERE id=?; commit per call
    # (crash safety: each verdict is durable immediately)

def reset_relevance(self) -> int
    # UPDATE segments SET relevant=NULL, relevance_source=NULL; returns rowcount
    # (used by `filter --alle`)

def count_segments_by_relevance(self) -> dict[str, int]
    # {"relevant": n(relevant=1), "irrelevant": n(relevant=0), "offen": n(relevant IS NULL)}

def iter_segments_with_document(self, *, only_relevant: bool = False,
                                relevanz: str | None = None) -> Iterator[sqlite3.Row]
    # ADDITIVE param. relevanz in {"relevant","irrelevant","offen"} filters
    # relevant=1 / relevant=0 / relevant IS NULL. Passing both only_relevant=True
    # and relevanz raises ValueError (programmer error, not localized).

def list_prompt_versions(self) -> list[sqlite3.Row]
    # id, hash, created_at, n_codings (LEFT JOIN count on codings), ordered by id

def document_created_span(self) -> tuple[str | None, str | None]
    # (MIN(created_at), MAX(created_at)) over documents; (None, None) when empty
```

### 1.3 `kodiak/i18n.py` (Wave 1, Agent A)

Add every key from §9 verbatim (EN + DE). Additionally **update the existing key**
`cli.review.invalid_stratum` so both texts list `zufall, dissens, gefiltert` as the
allowed values (keep placeholders unchanged).

### 1.4 `kodiak/relevance.py` — NEW (Wave 2, Agent B)

Two-stage relevance filter per plan §8.3. Owns only this file + `tests/test_relevance.py`.

```python
"""Two-stage relevance filter: keyword prefilter + cheap LLM confirmation."""

FILTER_SYSTEM_TEMPLATE: str   # German, model-facing. Role: assistant of a scientific
                              # content analysis; decide relevance for the study;
                              # placeholder {kontext} = codebuch.kontext.
                              # Demands JSON: {"relevant": true|false,
                              #   "beleg": "wörtliches Zitat aus dem Segment"}
                              # (beleg required only when relevant=true).

@dataclass
class FilterProgress:
    done: int
    total: int

@dataclass
class FilterResult:
    n_geprueft: int        # segments decided in this invocation
    n_relevant: int        # thereof relevant (incl. fail-open)
    n_irrelevant: int      # thereof discarded
    n_fehler: int          # thereof fail-open due to invalid LLM answers
    n_uebersprungen: int   # already decided, skipped (resume)

class MockRelevanceLLM:
    """Deterministic offline yes/no provider (provider='mock' or force_mock)."""
    # verdict: int(hashlib.sha256(segment_text.encode()).hexdigest(), 16) % 10 < 7
    # -> relevant (≈70 %); beleg = first sentence of the segment (reuse
    # coding._first_sentence logic — reimplement locally, do not import privates).
    def complete(self, system: str, user: str, *, response_format: dict | None = None) -> "LLMResponse"

def validate_filter_config(config: Config) -> None
    # raises KonfigurationsFehler:
    #   not config.relevanzfilter.aktiv                -> t("error.filter.nicht_aktiv")
    #   methode is None                                -> t("error.filter.methode_fehlt")
    #   methode in {"schlagwoerter","beides"} and no schlagwoerter
    #                                                  -> t("error.filter.schlagwoerter_fehlen", methode=...)
    #   methode in {"llm","beides"} and not modell     -> t("error.filter.modell_fehlt", methode=...)
    #   modell set but name not in config.modelle      -> t("error.filter.modell_unbekannt", name=...)
    #     (the referenced model MAY be aktiv=False — filter use is independent of coding)

def keyword_match(text: str, schlagwoerter: list[str]) -> bool
    # casefold + whitespace-collapse on both sides; True if ANY keyword is a substring

def run_relevance_filter(
    db: Database, config: Config, codebuch: Codebuch, *,
    env: Mapping[str, str],
    progress: Callable[[FilterProgress], None] | None = None,
    force_mock: bool = False,
    alle: bool = False,
    log_dir: Path | None = None,
) -> FilterResult
```

Behavior of `run_relevance_filter`:
1. `validate_filter_config(config)`.
2. `alle=True` → `db.reset_relevance()` first. Worklist = segments with
   `relevant IS NULL` (via `iter_segments_with_document(relevanz="offen")`);
   empty corpus (0 segments total) → `KodiakError(t("error.filter.keine_segmente"))`;
   empty worklist with segments present → return with `n_uebersprungen` only.
3. Stage semantics by `methode`:
   - `schlagwoerter`: hit → `relevant=1`, miss → `relevant=0`; source `schlagwort`.
   - `llm`: every segment → LLM verdict; source `llm` (or `llm_fehler`).
   - `beides`: keyword miss → `relevant=0`, source `schlagwort` (no LLM call);
     keyword hit → LLM verdict, source `llm`/`llm_fehler`.
4. LLM stage: resolve `ModellConfig` by name from `config.modelle`; provider =
   `MockRelevanceLLM` if `force_mock` or `provider == "mock"`, else
   `coding.LiteLLMProvider(modell, api_key)` with the key resolved like
   `coding.make_provider` does (raise `SchluesselFehlt` analogously — import it).
   Calls wrapped in `coding.call_with_backoff`. Prompt: system =
   `FILTER_SYSTEM_TEMPLATE.format(kontext=...)`, user = segment text between the
   `prompts.SEGMENT_MARKER_*` markers. `response_format=prompts.response_format()`.
5. Answer validation: JSON parse via `coding.parse_response`; `relevant` must be
   a bool; if `relevant` is true, `beleg` must pass `coding.quote_in_segment`.
   Invalid → ONE retry with a German error hint appended to the user prompt →
   still invalid → fail-open (`relevant=1`, source `llm_fehler`, `n_fehler += 1`).
6. Execution: `ThreadPoolExecutor(max_workers=modell.max_parallel)` for the LLM
   stage (keyword-only runs are sequential); every verdict written immediately via
   `db.set_relevance`. A `ProviderCallError` that survives backoff aborts the run:
   stop submitting, wait for in-flight futures, then raise
   `KodiakError(t("error.filter.provider", fehler=str(exc)))` — decided segments
   stay persisted, rerun resumes.
7. `log_dir` set → write `log/filter_<UTC-Zeitstempel>.jsonl`: first line
   `{"typ": "header", "methode": ..., "modell": ..., "schlagwoerter": [...],
   "prompt_template": FILTER_SYSTEM_TEMPLATE, "zeit": iso-utc}`; then one line per
   decided segment `{"segment_id", "relevant", "source", "beleg", "raw_response",
   "zeit"}` (`beleg`/`raw_response` null for keyword-only verdicts). Guard file
   writes with a `threading.Lock`.

### 1.5 `kodiak/importers/bundestag_opendata.py` — NEW (Wave 2, Agent C)

Owns this file, `kodiak/importers/__init__.py` (add the registration import line),
`tests/test_bundestag_opendata.py`, and the new fixture
`tests/fixtures/btp_beispiel.xml`.

```python
@register_importer("bundestag_opendata")
class BundestagOpendataImporter:
    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]
```

Params schema (validated up-front, localized `ImportFehler` on violation):

```yaml
params:
  wahlperioden: [20, 21]     # required, list[int], each >= 19
  fraktion: "CDU/CSU"        # optional: keep only speeches of this Fraktion
  von: "2020-01-01"          # optional ISO date (inclusive, sitting date)
  bis: "2025-12-31"          # optional ISO date (inclusive)
  rolle: "..."               # optional: substring match on the speaker's rolle
  offline: false             # true = never download; use daten/eingang/ only
  max_sitzungen: null        # optional int cap on processed sittings (preview/tests)
  liste_urls: null           # optional dict[str, str] {wahlperiode: index-url}
                             # overriding the built-in open-data index URLs
```

Behavior:
- **Cache-first:** XML files live in `<project_dir>/daten/eingang/` named
  `btp_<wp>_<sitzung>.xml`. Existing files are never re-downloaded (plan §8.1).
- **Download:** unless `offline`, fetch the Bundestag open-data index per
  Wahlperiode (the bundestag.de "Open Data" XML lists; agent verifies the current
  endpoint/URL pattern via web search during implementation and records it as a
  module constant `INDEX_URLS: dict[int, str]`, overridable via `liste_urls`),
  collect the per-sitting XML links, download missing ones with `requests`
  (timeout 30 s), save to the cache path. Network failure: if cached files exist →
  proceed on cache silently; if none → `ImportFehler(t("error.importers.btp.download_fehlgeschlagen", fehler=...))`.
  No index/no files at all → `t("error.importers.btp.keine_dateien")`.
- **Parse** with `xml.etree.ElementTree` (stdlib, no new dependency). For each
  `<rede>` in the document (BT-DTD, WP ≥ 19): sitting date from the protocol head
  (`<datum date="DD.MM.YYYY">` → ISO), speech id from `<rede id=...>`, lead
  speaker from the first `<p klasse="redner">` (`<redner id=...>` with
  vorname/nachname/fraktion/rolle where present).
- **Text extraction (binding):** iterate the children of `<rede>` in order and
  track the active speaker. The first `<p klasse="redner">` sets the lead speaker.
  Any later `<p klasse="redner">` (different redner id) or `<name>` element
  (presidium) switches the active speaker away; a `<p klasse="redner">` with the
  lead's id switches back. Collect only `<p>` elements (klasse != "redner")
  while the lead speaker is active; skip every `<kommentar>` (interjections are
  not the speaker's words). Join paragraphs with `"\n\n"` (paragraph structure
  feeds the `absaetze` segmenter). Speeches with empty text after extraction are
  skipped.
- **Filters:** `fraktion` compare after whitespace-normalization (incl. NBSP) and
  casefold; `von`/`bis` on the sitting date; `rolle` casefolded substring.
- **Document mapping:**
  `source_id = f"btp-{wp}-{sitzung}-{rede_id}"`,
  `title = f"{vorname} {nachname} ({fraktion}) — WP {wp}, Sitzung {sitzung}"`
  (omit the `({fraktion})` part when unknown), `date` = sitting date ISO,
  `meta = {"wahlperiode": wp, "sitzung": sitzung, "redner_id": ..., "redner": "...",
  "fraktion": ..., "rolle": ...}` (None values allowed).
- Malformed XML → `t("error.importers.btp.xml_ungueltig", datei=..., fehler=...)`.
- **Fixture** `tests/fixtures/btp_beispiel.xml`: schema-faithful to the BT
  plenary-protocol DTD (vorspann/kopfdaten with wahlperiode+sitzungsnr+datum,
  sitzungsverlauf, tagesordnungspunkt, ≥ 3 `<rede>` elements) but with **entirely
  fictional speakers, fictional fraktion names (e.g. "Fraktion A", "Fraktion B")
  and fictional text** — CLAUDE.md forbids real personal data or real quotes.
  Must include: a `<kommentar>`, a presidium interjection (`<name>` + paragraph
  that must NOT appear in the text), two fraktionen, two dates (for von/bis
  tests), and one rede with a `rolle`.

### 1.6 `kodiak/aggregate.py` (implement stub) + `kodiak/export.py` (Wave 2, Agent D)

Owns `kodiak/aggregate.py`, `kodiak/export.py`, `tests/test_aggregate.py`,
`tests/test_export.py`.

```python
# aggregate.py
def bucket_date(date: str, zeiteinheit: str) -> str
    # ISO labels: woche -> "2024-W05" (ISO week), monat -> "2024-03",
    # quartal -> "2024-Q1", jahr -> "2024". Raises ValueError on zeiteinheit "keine".

def build_timeseries(db: Database, config: Config, codebuch: Codebuch, *,
                     prompt_version_id: int) -> tuple["pd.DataFrame", list[str]]
    # Returns (df sorted ascending by bucket, localized warnings).

def export_timeseries(db: Database, config: Config, codebuch: Codebuch, *,
                      prompt_version_id: int, project_dir: Path,
                      out_dir: Path) -> tuple[Path | None, list[str]]
    # zeiteinheit == "keine" -> (None, []). Else writes out_dir/"zeitreihe.csv"
    # (UTF-8, point decimals, ISO buckets) and returns (path, warnings).
```

Timeseries semantics (binding):
- **Date per segment:** `documents.date` when `auswertung.datumsfeld` is `None` or
  `"date"`; otherwise the value of that key in `documents.meta_json` (must be ISO;
  non-ISO or missing → segment counts as undated). Undated segments are excluded;
  if any exist, warning `t("workflow.analyze.warn_undatiert", n=...)`.
- **Rows:** one per bucket that contains ≥ 1 dated segment.
- **Columns (exact order):** `zeiteinheit`, `n_segmente` (all segments in bucket),
  `n_relevant` + `salienz` (= n_relevant/n_segmente, only when
  `config.relevanzfilter.aktiv`; segments with `relevant IS NULL` count as not
  relevant for salience), then per codebook variable — ordinal:
  `<var>_mittelwert`, `<var>_n`; nominal: `<var>_anteil_<kategorie>` for every
  category plus `<var>_n` — then one column per external series (its `name`).
- **Aggregation basis:** consensus per segment over **valid LLM codings** of
  `prompt_version_id` (`export.consensus`: mode/median). Segments without an
  unambiguous consensus (`None`) are excluded from that variable's aggregate
  (`_n` counts only aggregated segments).
- **External series:** file resolved via `resolve_data_path(reihe.datei, project_dir)`;
  CSV must have columns `datum,wert` (header exactly; `wert` parsed as float,
  point decimal) → bucket by the same zeiteinheit → mean per bucket. Missing file →
  warning `t("workflow.analyze.warn_reihe_fehlt", name=..., datei=...)`, column
  skipped. Wrong columns → `KodiakError(t("error.aggregate.reihe_format", name=..., datei=...))`.

`export.py` changes: `export_long` and `export_wide` must **exclude rows with
`variable == RELEVANZ_VARIABLE`** (import the constant from `kodiak.config`).
Human relevance judgments surface only in `reliabilitaet.json` / reports.
No other export behavior changes.

### 1.7 `kodiak/coding.py` (Wave 2, Agent E — additive)

Owns `kodiak/coding.py`, `tests/test_coding.py`.

```python
def query_ollama_metadata(modell: ModellConfig, *, timeout: float = 5.0) -> dict
    # {"ollama_digest": str | None, "ollama_quantisierung": str | None}
    # api root = modell.base_url with a trailing "/v1" stripped, else
    # "http://localhost:11434". digest: GET {root}/api/tags, match models[].name
    # against modell.modell_id (also match "<id>:latest"). quantization:
    # POST {root}/api/show {"model": modell_id} -> details.quantization_level.
    # Any failure (network, JSON, missing keys) -> both values None. NEVER raises.
```

- `LiteLLMProvider.complete`: when `self.modell.seed is not None`, add
  `kwargs["seed"] = self.modell.seed`; always add `kwargs["drop_params"] = True`
  (providers without seed support silently ignore it).
- `_coder_params(modell)` gains `"seed": modell.seed`; `run_coding` merges the
  result of `query_ollama_metadata` into the params dict for `provider == "ollama"`
  models **before** `get_or_create_coder` (so digest/quantization land in
  `coders.params_json` at run start; mock/force-mock coders skip the query).
- `run_coding` additive keyword `log_dir: Path | None = None`. When set, each
  run appends to `log_dir/f"lauf_{run_id}.jsonl"`: one line per completed LLM call
  `{"segment_id", "repeat_index", "zeit": iso-utc, "raw_response",
  "valide_variablen": [...], "invalide_variablen": [...]}` — guarded by one
  `threading.Lock` per run file. Provider-error calls (no coding row) log
  `{"segment_id", "repeat_index", "zeit", "fehler": str(exc)}`.
- **Relevance gating in `run_coding`:** replace the hardcoded
  `only_relevant=False` with `only_relevant=config.relevanzfilter.aktiv`. When the
  filter is active, guard BEFORE building the worklist using
  `db.count_segments_by_relevance()`:
  `offen > 0` → `KodiakError(t("error.coding.filter_ausstehend", n=offen))`;
  `offen == 0 and relevant == 0` → `KodiakError(t("error.coding.keine_relevanten"))`.
  (Applies also when `segment_ids` is passed — pilot samples post-filter.)

### 1.8 `kodiak/workflow.py` + `kodiak/cli.py` (Wave 3, Agent F)

Owns both files, `tests/test_workflow.py`, `tests/conftest.py` (if needed).

```python
# workflow.py
def run_filter(db, config, codebuch, *, env, progress=None, force_mock=False,
               alle=False, log_dir: Path | None = None) -> "relevance.FilterResult"
    # thin delegate to relevance.run_relevance_filter (UI/CLI import workflow only)
```

- **`run_code`**: pass `log_dir=paths-derived log dir` into `run_coding` and,
  before starting, write the snapshots `log/config_<ts>.yaml` /
  `log/codebuch_<ts>.yaml` (verbatim copies of the current files). `run_code`'s
  signature is extended additively (e.g. keyword `log_dir: Path | None = None`;
  callers in cli/ui pass `project_paths(...).log`). Same snapshot behavior in
  `run_filter` (delegating the JSONL to relevance via `log_dir`).
- **`draw_review_sample`** (additive behavior):
  - When `config.relevanzfilter.aktiv`, the `zufall` stratum draws from
    **relevant segments only** (`relevanz="relevant"`) — the coded population.
    Guard like coding: `offen > 0` → `KodiakError(t("error.coding.filter_ausstehend", n=...))`.
  - New stratum `gefiltert` (only when filter active and `n_irrelevant > 0`):
    from segments with `relevant = 0`,
    `k_gef = min(n_irrelevant, max(round(n_irrelevant * gefiltert_prozent / 100), gefiltert_min_n))`
    (Hare apportionment over month strata, same helper as zufall). Rows appended
    with `stratum="gefiltert"` after dissens rows.
  - pruefliste CSV columns now:
    `["segment_id","document_id","source_id","datum","text","stratum"] + variablen
    + ["_relevanz","codierer"]` (`_relevanz` always present, values empty).
- **`_read_strata`** returns three sets `(zufall_ids, dissens_ids, gefiltert_ids)`
  (private — signature change allowed); accepts `gefiltert` as valid stratum.
  `load_review_sample` likewise.
- **`import_review_csv`** `_relevanz` rules (whole-file validation before writing,
  as in M1 §6.8):
  - accepted `_relevanz` values (case-insensitive): `1|0|ja|nein|yes|no` → stored
    `"1"`/`"0"`; anything else → `t("error.review.relevanz_wert", wert=...)`.
  - files WITHOUT a `_relevanz` column stay valid (backward compat) iff they
    contain no `gefiltert` rows.
  - `gefiltert` rows MUST have `_relevanz` → else `t("error.review.relevanz_fehlt", zeile=...)`.
  - any row with `_relevanz` = nein: all variable cells must be empty →
    else `t("error.review.variablen_bei_nein", zeile=...)`.
  - `_relevanz` values are stored as codings (`variable=RELEVANZ_VARIABLE`,
    `valid=1`, `raw_response=""`) via the same human-coder path; `--ersetzen`
    covers them too.
- **`run_pilot`**: when the filter is active, sample from relevant segments only,
  with the same `filter_ausstehend` guard.
- **`run_analyze`** additions (order after the existing blocks):
  1. **False-negative estimate** (filter active only): over `gefiltert_ids`,
     collect human codings with `variable == RELEVANZ_VARIABLE`; per segment
     majority vote (tie → relevant, conservative); estimate
     `fn_quote = n_relevant_laut_mensch / n_bewertet` with a Wilson 95 % CI
     (helper `_wilson_ci(k, n) -> tuple[float, float]`). Result dict:
     `{"n_verworfen": total relevant=0, "n_stichprobe": len(gefiltert_ids),
     "n_bewertet", "n_relevant_laut_mensch", "fn_quote", "ci_low", "ci_high",
     "n_codierer"}`; `None` when no judgments exist.
     `reliabilitaet.json` gains `"filter_validierung": {"aktiv": bool,
     "schaetzung": <dict|None>}` whenever the filter is active.
     CLI prints `t("cli.analyze.fn_quote", ...)` or falls back to the existing
     `t("report.fn_hinweis")` warning.
  2. **Time series:** call `aggregate.export_timeseries(...)`; extend the result
     object with `zeitreihe_pfad: Path | None`; surface its warnings.
  3. **Methods report:** call `reports.render_methods_report(...)` (1.9)
     whenever `html_reports=True` (same gate and lazy import as the HTML
     reports; independent of zeiteinheit); extend result with
     `methodenbericht_pfad: Path | None`.
  4. Pass `fn_schaetzung` into `render_reliability_report` (additive param).
- **cli.py:** new subcommand `filter` (shared project options, plus `--mock`
  reusing `cli.args.mock`, plus `--alle` with help `cli.args.filter_alle`);
  `cmd_filter` prints `t("cli.filter.done", ...)` and exits non-zero on
  `KodiakError`. `cmd_analyze` prints the new output paths and the FN line.
  Filter progress uses the generic progress pattern with
  `t("cli.filter.progress", done=..., total=...)`.

### 1.9 `kodiak/reports.py` + `templates/` (Wave 3, Agent G)

Owns `kodiak/reports.py`, `templates/report_reliabilitaet.html.j2`,
`templates/methodenbericht.md.j2` (new), `tests/test_reports.py`.

```python
def render_reliability_report(*, config, codebuch, blocks, confusion, coder_stats,
                              n_segments, prompt_version_hash, warnings,
                              fn_hint: bool,
                              fn_schaetzung: Mapping | None = None,   # ADDITIVE
                              out_path: Path) -> Path

def render_methods_report(
    db: Database, config: Config, codebuch: Codebuch, *,
    prompt_version_id: int,
    analyze_summary: Mapping,          # the reliabilitaet.json dict (already built)
    sample_info: Mapping | None,       # {"n_zufall","n_dissens","n_gefiltert"} or None
    fn_schaetzung: Mapping | None,
    zeitreihe_pfad: Path | None,
    out_dir: Path,
) -> Path                              # writes out_dir/"methodenbericht.md"
```

- Reliability template: when `fn_schaetzung` is set, render a neutral box with
  heading `t("report.fn_titel")` and body `t("report.fn_schaetzung", ...)`
  **instead of** the red `report.fn_hinweis` box; the red box remains for
  `fn_hint and not fn_schaetzung` (AC #12).
- `methodenbericht.md.j2` renders in `config.sprache` via injected `t`, with the
  §9 `report.methode.*` keys, sections in this order: title + generation note /
  data source & corpus / relevance filter (incl. FN estimate or explicit
  missing-estimate hint — AC #12) / coders (table: name, provider, model ID,
  parameters incl. seed + ollama digest/quantization from `coders.params_json`,
  run periods+status from `runs`) / prompt versions (table over
  `db.list_prompt_versions()`: hash short (first 12 chars), created_at,
  n_codings, "active" marker for the analyzed version; note text
  `report.methode.prompts_hinweis`) / coding procedure (k, validation, retry) /
  review sample (strata sizes + sampling probabilities: `p = k/N` per stratum,
  formatted as percentages; or `report.methode.stichprobe_fehlt`) / reliability
  (alpha table from `analyze_summary` blocks: scope, coder group, segment set, n,
  per-variable alpha + CI + percent agreement; the mandatory framing text
  `report.methode.rel_hinweis` — never present LLM×LLM as validity!) /
  invalid rates per coder (`db.coding_stats_by_coder`) / time aggregation
  (text or `report.methode.zeitreihe_keine`) / data protection (list every
  configured provider: name, provider type, base_url or "local") /
  reproducibility (seed/digest note, `log/` pointer) / limitations (5 fixed
  bullets `report.methode.lim_1..5`).
- Numbers preformatted in Python (§0). Markdown tables with `|` syntax.

### 1.10 UI (Wave 4, Agent H)

Owns `kodiak/ui/review.py`, `kodiak/ui/dashboard.py`, `kodiak/ui/forms.py`,
`kodiak/ui/results.py`, `kodiak/ui/pilot.py` (only if the filter guard needs a
message there), `tests/test_ui_*.py`.

Binding UX design:
- **Blind-coding flow (`review.py`):** when `config.relevanzfilter.aktiv`, EVERY
  card starts with the relevance question — heading `t("ui.review.relevanz_frage")`,
  caption `t("ui.review.relevanz_hinweis")`, two buttons
  `t("ui.review.relevanz_ja")` / `t("ui.review.relevanz_nein")`.
  Rationale (binding): asking only on `gefiltert` cards would leak the stratum
  and break blindness — so the question is uniform across all strata.
  Answer stored immediately as a human coding (`variable=RELEVANZ_VARIABLE`,
  value `"1"`/`"0"`) through the same persistence path as variable clicks.
  On "Nicht relevant": skip the variable questions, advance to the next card.
  On "Relevant": show the variable buttons as in M3. A card counts as complete
  when `_relevanz` is answered and (if relevant) all variables are coded.
  Resume/progress logic includes `_relevanz`. Keyboard shortcuts: `j` = relevant,
  `n` = not relevant (documented in the existing shortcut hint). Filter inactive →
  flow is byte-identical to M3.
- **Dashboard (`dashboard.py`):** new card "Relevanzfilter" between Segment and
  Code, rendered ONLY when `config.relevanzfilter.aktiv` (minimal path keeps five
  cards). Contents: description `ui.dashboard.card_filter.desc`, status line
  `ui.dashboard.card_filter.status` (from `db.count_segments_by_relevance()`),
  checkbox `ui.dashboard.card_filter.alle`, mock checkbox (reuse the code card's
  existing mock-label key), start button `ui.dashboard.card_filter.start`.
  Long runs use the established thread + polled-progress pattern
  (`_start_code_thread` analog) with `FilterProgress`; completion shows
  `ui.dashboard.card_filter.done`. The code card shows the localized
  `error.coding.filter_ausstehend` guard message when applicable.
- **Forms (`forms.py`):** pruefung section (wizard step 6 + settings) gains the
  two fields `gefiltert_prozent` / `gefiltert_min_n` (number inputs, labels
  `ui.wizard.step6.gefiltert_prozent` / `..gefiltert_min_n`, help
  `ui.wizard.step6.gefiltert_hilfe`), shown only when the filter is active.
- **Results (`results.py`):** download buttons for `zeitreihe.csv`
  (`ui.results.zeitreihe`, only when the file exists) and `methodenbericht.md`
  (`ui.results.methodenbericht`).

### 1.11 Integration & examples (Wave 4, Agent I)

Owns `tests/test_integration.py`, `examples/beispiel_config.yaml` (comment/section
updates only), `tests/fixtures/` shared fixtures other than the BTP XML.

- `examples/beispiel_config.yaml`: set `auswertung: {zeiteinheit: monat}` (the
  example data has dates → the example run now produces `zeitreihe.csv`);
  `relevanzfilter` stays `aktiv: false` (minimal path). Add brief comments
  pointing at `gefiltert_prozent`/`gefiltert_min_n` and `seed`.
- New E2E test (mock-LLM, tmp project copied from `examples/`), covering in ONE
  flow: import → segment → **filter** (config overridden: `aktiv: true`,
  `methode: beides`, keywords matching ~half the example texts, filter model =
  mock) → code (`--mock` semantics) → `draw_review_sample` (asserts all three
  strata present, zufall drawn from relevant only) → simulated human CSV import
  incl. `_relevanz` (both ja and nein cases, on gefiltert AND zufall rows) →
  analyze → assertions: `filter_validierung.schaetzung` in `reliabilitaet.json`
  with plausible `fn_quote`; `zeitreihe.csv` exists with expected columns;
  `methodenbericht.md` exists and contains the FN figures and the seed;
  `log/` contains config/codebook snapshots + `lauf_*.jsonl` + `filter_*.jsonl`;
  `datensatz.csv` contains no `_relevanz` rows.
- Regression tests: (a) AC #8 — undated corpus, no filter, `zeiteinheit: keine` →
  full run, NO `zeitreihe.csv`, no warnings about dates; (b) filter-resume —
  kill/rerun `filter` leaves no segment decided twice (`relevance_source` stable);
  (c) coding with active filter codes only relevant segments.

---

## 2. Dependency waves (disjoint file ownership)

| Wave | Agent | Owns (exclusively) |
|---|---|---|
| 1 | A | `kodiak/config.py`, `kodiak/db.py`, `kodiak/i18n.py`, `tests/test_config.py`, `tests/test_db.py`, `tests/test_i18n.py` |
| 2 | B | `kodiak/relevance.py`, `tests/test_relevance.py` |
| 2 | C | `kodiak/importers/bundestag_opendata.py`, `kodiak/importers/__init__.py`, `tests/test_bundestag_opendata.py`, `tests/fixtures/btp_beispiel.xml` |
| 2 | D | `kodiak/aggregate.py`, `kodiak/export.py`, `tests/test_aggregate.py`, `tests/test_export.py` |
| 2 | E | `kodiak/coding.py`, `tests/test_coding.py` |
| 3 | F | `kodiak/workflow.py`, `kodiak/cli.py`, `tests/test_workflow.py` |
| 3 | G | `kodiak/reports.py`, `templates/*`, `tests/test_reports.py` |
| 4 | H | `kodiak/ui/*`, `tests/test_ui_*.py` |
| 4 | I | `tests/test_integration.py`, `examples/*`, `tests/fixtures/` (except BTP XML) |

Cross-imports are allowed read-only (B imports from `coding`/`prompts`; D imports
`export.consensus`; everyone imports `config`/`db`/`i18n`). Full `pytest` runs
after each wave; failures go back to the owning agent.

---

## 3. Test plan per module (new/extended)

- **test_config**: gefiltert defaults (5.0/30) + range validators; `seed` default
  42, None allowed; `_`-prefixed variable name rejected (localized message);
  `RELEVANZ_VARIABLE` constant exists.
- **test_db**: `set_relevance`/`reset_relevance` round-trip;
  `count_segments_by_relevance` all three buckets; `iter_segments_with_document`
  `relevanz=` filter + ValueError on conflicting params; `list_prompt_versions`
  ordering + counts; `document_created_span` empty and filled.
- **test_i18n**: §9 keys present in EN+DE with identical placeholder sets
  (existing catalog test covers this automatically); `cli.review.invalid_stratum`
  mentions `gefiltert`.
- **test_relevance**: keyword matching (case, whitespace, umlauts); methode
  semantics (schlagwoerter/llm/beides incl. beides-skips-LLM-on-miss); fail-open
  after retry (`llm_fehler`, counted); resume skips decided; `alle` resets;
  validate_filter_config error matrix; MockRelevanceLLM determinism; JSONL log
  contents; provider-error abort keeps partial verdicts.
- **test_bundestag_opendata**: fixture parse → n speeches, source_id/title/date/
  meta correct; kommentar + presidium text excluded; fraktion/von/bis/rolle
  filters; cache short-circuit (no network touched when files exist — download
  function monkeypatched to fail); offline mode; param validation errors;
  registry (`get_importer("bundestag_opendata")`).
- **test_aggregate**: `bucket_date` all four units incl. ISO-week edge (Jan 1);
  hand-computed timeseries on a mini-DB (ordinal mean, nominal shares, salience,
  undated warning, ambiguous-consensus exclusion); external series merge + missing
  file warning + format error; `zeiteinheit: keine` → (None, []).
- **test_export**: `_relevanz` rows excluded from long+wide (regression: normal
  rows unchanged).
- **test_coding**: seed lands in kwargs + drop_params always set; seed None omits;
  `_coder_params` includes seed; `query_ollama_metadata` with mocked requests
  (success, network failure → Nones, /v1 stripping); relevance gating (offen>0
  error, keine_relevanten error, only-relevant worklist); JSONL run log lines.
- **test_workflow**: gefiltert stratum size formula (min/max/prozent interplay);
  zufall-from-relevant-only; `_read_strata` 3-tuple + gefiltert acceptance;
  pruefliste has `_relevanz` column; import rules (value normalization, nein →
  variables-empty enforcement, gefiltert requires `_relevanz`, backward compat
  without column); FN estimate math incl. majority + tie + Wilson CI reference
  values; `filter_validierung` in reliabilitaet.json; snapshots written;
  pilot gating.
- **test_reports**: fn_schaetzung box replaces fn_hinweis; methodenbericht renders
  EN and DE, contains all section headings, seed, digest, FN numbers, prompt
  versions, sampling probabilities; missing sample → stichprobe_fehlt.
- **test_ui_***: review flow with active filter (relevance question first, nein
  skips variables, `_relevanz` persisted, filter-off unchanged); dashboard filter
  card visibility + counts; forms gefiltert fields; results downloads.
- **test_integration**: §1.11.

---

## 4. Key design decisions (rationale — mirror into ENTSCHEIDUNGEN.md at close)

1. **Relevance question on every card (filter active)** — asking only on
   `gefiltert` cards would reveal the stratum and break blind coding; uniform
   questioning keeps the FN estimate honest and yields precision info on the
   random stratum for free.
2. **`_relevanz` as reserved coding variable** — reuses UNIQUE/resume/CSV
   machinery instead of a new table; excluded from alpha/exports; codebook
   variable names starting with `_` are now rejected.
3. **Fail-open filter** (`llm_fehler`) — an unvalidatable filter answer must not
   silently discard data; the segment is coded and the failure is counted and
   logged.
4. **Seed default 42 + LiteLLM `drop_params`** — plan §8.4 wants seeds set where
   supported; drop_params makes it safe across providers.
5. **Ollama digest best-effort at run start** — never blocks a run; absence is
   recorded as `null` in `params_json`.
6. **Timeseries aggregates consensus labels** (mode/median over valid LLM
   codings) — matches plan §8.7's "Konsenslabel" definition and keeps
   `zeitreihe.csv` per-segment-model-agnostic.
7. **External-series problems warn + skip** (missing file) but hard-fail on
   format errors — a moved file shouldn't kill analyze; a malformed file is a
   data error the user must see.
8. **`log/` archival** — plan §8.8/§9 Vollarchivierung: JSONL per run + config/
   codebook snapshots; DB remains the source of truth, log/ is the audit trail.
9. **Examples get `zeiteinheit: monat`, filter stays off** — the tutorial shows
   the timeseries without complicating the minimal path (AC #8 covered by tests).

## 5. Risks / gotchas for reviewers

- The Bundestag index endpoint is verified at implementation time (web) and kept
  overridable via `params.liste_urls`; tests never hit the network.
- `iter_segments_with_document(only_relevant=True)` filters `relevant = 1` —
  NULL is excluded; hence the mandatory `filter_ausstehend` guard before coding.
- pruefliste backward compat: M3-era CSVs (no `_relevanz` column) must import
  unchanged as long as they contain no `gefiltert` rows.
- Wilson CI, not normal approximation — small n (30) with small p.
- Two mock layers exist now: `MockLLM` (codebook answers) and `MockRelevanceLLM`
  (yes/no). `force_mock` in the filter does NOT rename coders (filter has none).
- JSONL writers need per-file locks (thread pools!).
- `zeitreihe.csv` must not exist after a `zeiteinheit: keine` run — tests assert
  absence, not just skipping.

## 6. Acceptance criteria mapping (plan §15)

- **#2** examples run (mock) now also yields `methodenbericht.md`, `log/`
  contents, and (with `zeiteinheit: monat`) `zeitreihe.csv` → all §8.8 outputs.
- **#7** generic project unaffected: new features are config-gated.
- **#8** undated/`keine` project: no timeseries, no date warnings, full run green.
- **#12** FN estimate produced from `stratum=gefiltert`; without judgments both
  reliability and methods report show the explicit hint.
- **#13** every new string EN+DE via catalog; methodenbericht renders in
  `config.sprache`.

---

## 7. UI text & flow ownership note

All German/English user-facing texts for M4 are fixed in §9. Agents must not
paraphrase them. Layout prose in §1.10 is binding design.

---

## 9. i18n catalog additions (binding EN/DE texts)

Format: `key` — EN | DE. Placeholders must match exactly.

**Config validation**
- `error.config.gefiltert_prozent` — "pruefung.gefiltert_prozent must be between 0 and 100." | "pruefung.gefiltert_prozent muss zwischen 0 und 100 liegen."
- `error.config.gefiltert_min_n` — "pruefung.gefiltert_min_n must be 0 or greater." | "pruefung.gefiltert_min_n muss 0 oder größer sein."
- `error.config.variable_name_reserved` — "Variable name '{name}' is reserved: names starting with '_' are used internally." | "Variablenname ‚{name}‘ ist reserviert: Namen mit führendem ‚_‘ werden intern verwendet."

**Relevance filter (module + CLI)**
- `error.filter.nicht_aktiv` — "The relevance filter is not enabled (relevanzfilter.aktiv: false)." | "Der Relevanzfilter ist nicht aktiviert (relevanzfilter.aktiv: false)."
- `error.filter.methode_fehlt` — "relevanzfilter.methode is not set (schlagwoerter | llm | beides)." | "relevanzfilter.methode ist nicht gesetzt (schlagwoerter | llm | beides)."
- `error.filter.schlagwoerter_fehlen` — "Method '{methode}' requires a non-empty keyword list (relevanzfilter.schlagwoerter)." | "Methode ‚{methode}‘ erfordert eine nicht-leere Schlagwortliste (relevanzfilter.schlagwoerter)."
- `error.filter.modell_fehlt` — "Method '{methode}' requires a filter model (relevanzfilter.modell)." | "Methode ‚{methode}‘ erfordert ein Filtermodell (relevanzfilter.modell)."
- `error.filter.modell_unbekannt` — "Filter model '{name}' is not defined under 'modelle'." | "Filtermodell ‚{name}‘ ist unter ‚modelle‘ nicht definiert."
- `error.filter.keine_segmente` — "No segments to filter. Run segmentation first." | "Keine Segmente zum Filtern vorhanden. Zuerst die Segmentierung ausführen."
- `error.filter.provider` — "Provider error during relevance filtering: {fehler} Segments decided so far are stored; rerun the filter to resume." | "Provider-Fehler beim Relevanzfilter: {fehler} Bereits entschiedene Segmente sind gespeichert; Filter erneut starten, um fortzusetzen."
- `cli.filter.help` — "Run the two-stage relevance filter over all segments" | "Zweistufigen Relevanzfilter über alle Segmente laufen lassen"
- `cli.args.filter_alle` — "Re-evaluate all segments (default: only undecided ones)" | "Alle Segmente neu bewerten (Standard: nur unentschiedene)"
- `cli.filter.progress` — "{done}/{total} segments checked" | "{done}/{total} Segmente geprüft"
- `cli.filter.done` — "Relevance filter finished: {n_relevant} relevant, {n_irrelevant} discarded, {n_fehler} kept after invalid answers (fail-open), {n_uebersprungen} already decided." | "Relevanzfilter abgeschlossen: {n_relevant} relevant, {n_irrelevant} verworfen, {n_fehler} nach ungültigen Antworten behalten (fail-open), {n_uebersprungen} bereits entschieden."

**Coding guards**
- `error.coding.filter_ausstehend` — "The relevance filter is enabled, but {n} segments are still undecided. Run 'kodiak filter' first (or use the filter card in the dashboard)." | "Der Relevanzfilter ist aktiviert, aber {n} Segmente sind noch unentschieden. Zuerst ‚kodiak filter‘ ausführen (oder die Filter-Karte im Dashboard nutzen)."
- `error.coding.keine_relevanten` — "The relevance filter discarded every segment — nothing to code." | "Der Relevanzfilter hat alle Segmente verworfen — nichts zu codieren."

**Bundestag importer**
- `error.importers.btp.wahlperioden_fehlt` — "Parameter 'wahlperioden' (list of election periods, each 19 or higher) is required." | "Parameter ‚wahlperioden‘ (Liste von Wahlperioden, jeweils mindestens 19) ist erforderlich."
- `error.importers.btp.wahlperiode_ungueltig` — "Election period '{wert}' is invalid: the structured open-data XML starts with period 19." | "Wahlperiode ‚{wert}‘ ist ungültig: Das strukturierte Open-Data-XML beginnt mit Wahlperiode 19."
- `error.importers.btp.datum_ungueltig` — "Parameter '{feld}' is not an ISO date (YYYY-MM-DD): {wert}" | "Parameter ‚{feld}‘ ist kein ISO-Datum (JJJJ-MM-TT): {wert}"
- `error.importers.btp.xml_ungueltig` — "Cannot parse plenary protocol XML '{datei}': {fehler}" | "Plenarprotokoll-XML ‚{datei}‘ kann nicht gelesen werden: {fehler}"
- `error.importers.btp.download_fehlgeschlagen` — "Download from the Bundestag open-data portal failed ({fehler}) and no cached XML exists in daten/eingang/. Check the connection, or place XML files there and set 'offline: true'." | "Download vom Open-Data-Portal des Bundestags fehlgeschlagen ({fehler}) und kein zwischengespeichertes XML in daten/eingang/ vorhanden. Verbindung prüfen oder XML-Dateien dort ablegen und ‚offline: true‘ setzen."
- `error.importers.btp.keine_dateien` — "No plenary protocol XML found: nothing was downloaded and daten/eingang/ contains no matching files." | "Kein Plenarprotokoll-XML gefunden: Es wurde nichts heruntergeladen und daten/eingang/ enthält keine passenden Dateien."

**Review / `_relevanz`**
- `ui.review.relevanz_frage` — "Is this segment relevant to the research question?" | "Ist dieses Segment für die Untersuchungsfrage relevant?"
- `ui.review.relevanz_hinweis` — "Answer this first — the category questions appear only for relevant segments." | "Zuerst beantworten — die Kategorienfragen erscheinen nur bei relevanten Segmenten."
- `ui.review.relevanz_ja` — "Relevant" | "Relevant"
- `ui.review.relevanz_nein` — "Not relevant" | "Nicht relevant"
- `error.review.relevanz_wert` — "Column '_relevanz' contains an invalid value '{wert}' (allowed: ja/nein, yes/no, 1/0)." | "Spalte ‚_relevanz‘ enthält einen ungültigen Wert ‚{wert}‘ (erlaubt: ja/nein, yes/no, 1/0)."
- `error.review.relevanz_fehlt` — "Row {zeile}: '_relevanz' is required for stratum 'gefiltert' rows." | "Zeile {zeile}: ‚_relevanz‘ ist für Zeilen des Stratums ‚gefiltert‘ erforderlich."
- `error.review.variablen_bei_nein` — "Row {zeile}: variable cells must be empty when '_relevanz' is 'nein'." | "Zeile {zeile}: Variablenfelder müssen leer sein, wenn ‚_relevanz‘ ‚nein‘ ist."

**Dashboard filter card**
- `ui.dashboard.card_filter.title` — "Relevance filter" | "Relevanzfilter"
- `ui.dashboard.card_filter.desc` — "Two-stage filter: keywords and/or a cheap LLM decide which segments get coded." | "Zweistufiger Filter: Schlagwörter und/oder ein günstiges LLM entscheiden, welche Segmente codiert werden."
- `ui.dashboard.card_filter.status` — "{relevant} relevant · {irrelevant} discarded · {offen} undecided" | "{relevant} relevant · {irrelevant} verworfen · {offen} unentschieden"
- `ui.dashboard.card_filter.alle` — "Re-evaluate all segments" | "Alle Segmente neu bewerten"
- `ui.dashboard.card_filter.start` — "Run filter" | "Filter starten"
- `ui.dashboard.card_filter.running` — "Filter running…" | "Filter läuft…"
- `ui.dashboard.card_filter.done` — "Filter finished: {n_relevant} relevant, {n_irrelevant} discarded." | "Filter abgeschlossen: {n_relevant} relevant, {n_irrelevant} verworfen."

**Wizard/settings (pruefung section)**
- `ui.wizard.step6.gefiltert_prozent` — "Sample of discarded segments (%)" | "Stichprobe verworfener Segmente (%)"
- `ui.wizard.step6.gefiltert_min_n` — "Minimum discarded-sample size" | "Mindestgröße der Verworfenen-Stichprobe"
- `ui.wizard.step6.gefiltert_hilfe` — "Humans blindly judge a random sample of discarded segments so the filter's false-negative rate can be estimated." | "Menschen beurteilen blind eine Zufallsstichprobe verworfener Segmente, damit die False-Negative-Quote des Filters geschätzt werden kann."

**Analyze / reports (FN + timeseries)**
- `cli.analyze.fn_quote` — "False-negative estimate of the relevance filter: {quote} ({n_relevant} of {n_bewertet} discarded segments judged relevant; 95 % CI {ci_low}–{ci_high})." | "False-Negative-Schätzung des Relevanzfilters: {quote} ({n_relevant} von {n_bewertet} verworfenen Segmenten als relevant beurteilt; 95-%-KI {ci_low}–{ci_high})."
- `report.fn_titel` — "Relevance-filter validation" | "Validierung des Relevanzfilters"
- `report.fn_schaetzung` — "False-negative estimate: {quote} of the discarded segments were judged relevant by human coders ({n_relevant} of {n_bewertet}; 95 % CI {ci_low}–{ci_high}; {n_codierer} coder(s), sample of {n_stichprobe} from {n_verworfen} discarded segments)." | "False-Negative-Schätzung: {quote} der verworfenen Segmente wurden von menschlichen Codierern als relevant beurteilt ({n_relevant} von {n_bewertet}; 95-%-KI {ci_low}–{ci_high}; {n_codierer} Codierer, Stichprobe von {n_stichprobe} aus {n_verworfen} verworfenen Segmenten)."
- `workflow.analyze.warn_undatiert` — "{n} segments have no usable date and were excluded from the time series." | "{n} Segmente ohne verwertbares Datum wurden aus der Zeitreihe ausgeschlossen."
- `workflow.analyze.warn_reihe_fehlt` — "External series '{name}': file '{datei}' not found — column skipped." | "Externe Reihe ‚{name}‘: Datei ‚{datei}‘ nicht gefunden — Spalte übersprungen."
- `error.aggregate.reihe_format` — "External series '{name}': expected columns 'datum,wert' in '{datei}'." | "Externe Reihe ‚{name}‘: erwartet Spalten ‚datum,wert‘ in ‚{datei}‘."

**Results page**
- `ui.results.zeitreihe` — "Time series (CSV)" | "Zeitreihe (CSV)"
- `ui.results.methodenbericht` — "Methods report (Markdown)" | "Methodenbericht (Markdown)"

**Methods report** (`report.methode.*`)
- `report.methode.titel` — "Methods report" | "Methodenbericht"
- `report.methode.generiert` — "Auto-generated by kodiak on {datum}. Every figure is traceable to raw responses in the project database and in ergebnisse/log/." | "Automatisch erzeugt von kodiak am {datum}. Jede Zahl ist bis zu den Rohantworten in der Projektdatenbank und in ergebnisse/log/ rückverfolgbar."
- `report.methode.h_daten` — "Data source and corpus" | "Datenquelle und Korpus"
- `report.methode.daten_quelle` — "Importer: {importer}" | "Importer: {importer}"
- `report.methode.daten_params` — "Import parameters: {params}" | "Import-Parameter: {params}"
- `report.methode.daten_zeitraum` — "Import period (first/last document added): {von} – {bis}" | "Importzeitraum (erstes/letztes Dokument angelegt): {von} – {bis}"
- `report.methode.daten_n` — "{n_dokumente} documents, {n_segmente} segments (segmentation: {strategie})." | "{n_dokumente} Dokumente, {n_segmente} Segmente (Segmentierung: {strategie})."
- `report.methode.h_filter` — "Relevance filter" | "Relevanzfilter"
- `report.methode.filter_inaktiv` — "No relevance filter was used; every segment was coded." | "Es wurde kein Relevanzfilter eingesetzt; alle Segmente wurden codiert."
- `report.methode.filter_aktiv` — "Two-stage relevance filter (method: {methode}). {n_relevant} of {n_gesamt} segments were kept ({quote}); {n_irrelevant} were discarded." | "Zweistufiger Relevanzfilter (Methode: {methode}). {n_relevant} von {n_gesamt} Segmenten wurden behalten ({quote}); {n_irrelevant} wurden verworfen."
- `report.methode.filter_schlagwoerter` — "Keywords: {liste}" | "Schlagwörter: {liste}"
- `report.methode.filter_modell` — "Confirmation model: {modell}" | "Bestätigungsmodell: {modell}"
- `report.methode.h_modelle` — "Coders (models)" | "Codierer (Modelle)"
- `report.methode.mod_name` — "Name" | "Name"
- `report.methode.mod_provider` — "Provider" | "Provider"
- `report.methode.mod_id` — "Model ID" | "Modell-ID"
- `report.methode.mod_params` — "Parameters" | "Parameter"
- `report.methode.mod_runs` — "Runs (period, status)" | "Läufe (Zeitraum, Status)"
- `report.methode.h_prompts` — "Prompt versions" | "Prompt-Versionen"
- `report.methode.prompts_hinweis` — "All prompt/codebook versions that were ever coded with are listed, including pilot iterations — this documents the search process and counters selective reporting." | "Alle Prompt-/Codebuch-Versionen, mit denen jemals codiert wurde, sind aufgeführt, einschließlich Pilot-Iterationen — das dokumentiert den Suchprozess und beugt selektivem Berichten vor."
- `report.methode.prompt_aktiv` — "active" | "aktiv"
- `report.methode.h_codierung` — "Coding procedure" | "Codierverfahren"
- `report.methode.codierung_text` — "Each segment was coded independently by every active model (k = {k} repetition(s) per segment and variable). Every answer was validated: JSON schema, allowed categories, and a literal quote check against the segment. Invalid answers received one retry and were otherwise stored as invalid and excluded from all analyses." | "Jedes Segment wurde von jedem aktiven Modell unabhängig codiert (k = {k} Wiederholung(en) pro Segment und Variable). Jede Antwort wurde validiert: JSON-Schema, erlaubte Kategorien und wörtlicher Beleg-Check gegen das Segment. Ungültige Antworten erhielten einen Wiederholungsversuch und wurden andernfalls als ungültig gespeichert und aus allen Auswertungen ausgeschlossen."
- `report.methode.h_stichprobe` — "Manual review sample" | "Manuelle Prüfstichprobe"
- `report.methode.stichprobe_design` — "Stratified random sample over time: {n_zufall} segments ({p_zufall} of the coded population; configured: {prozent} %, minimum {min_n})." | "Geschichtete Zufallsstichprobe über den Zeitraum: {n_zufall} Segmente ({p_zufall} der codierten Population; konfiguriert: {prozent} %, Minimum {min_n})."
- `report.methode.stichprobe_dissens` — "Additionally {n_dissens} disagreement cases (separate stratum; diagnostic only, never part of a reportable value)." | "Zusätzlich {n_dissens} Dissens-Fälle (eigenes Stratum; nur diagnostisch, nie Teil eines berichtbaren Werts)."
- `report.methode.stichprobe_gefiltert` — "Additionally {n_gefiltert} discarded segments ({p_gefiltert} of the discarded population) for the false-negative estimate." | "Zusätzlich {n_gefiltert} verworfene Segmente ({p_gefiltert} der verworfenen Population) für die False-Negative-Schätzung."
- `report.methode.stichprobe_fehlt` — "No review sample has been drawn yet." | "Es wurde noch keine Prüfstichprobe gezogen."
- `report.methode.h_reliabilitaet` — "Reliability" | "Reliabilität"
- `report.methode.rel_hinweis` — "The primary reportable figure is human×LLM agreement on the random sample. Agreement between LLMs is reported strictly as consistency between models — correlated errors mean it must never be read as evidence of validity." | "Die primäre berichtbare Kennzahl ist die Mensch×LLM-Übereinstimmung auf der Zufallsstichprobe. Übereinstimmung zwischen LLMs wird ausschließlich als Konsistenz zwischen Modellen berichtet — wegen korrelierter Fehler darf sie nie als Validitätsnachweis gelesen werden."
- `report.methode.h_invalid` — "Invalid-answer rates" | "Quoten ungültiger Antworten"
- `report.methode.h_zeitreihe` — "Time aggregation" | "Zeitaggregation"
- `report.methode.zeitreihe_text` — "Codings were aggregated per {zeiteinheit} (consensus per segment: mode for nominal, median for ordinal variables); salience = share of relevant segments per period. External series merged: {reihen}." | "Codierungen wurden pro {zeiteinheit} aggregiert (Konsens pro Segment: Modus bei nominalen, Median bei ordinalen Variablen); Salienz = Anteil relevanter Segmente pro Zeiteinheit. Zusammengeführte externe Reihen: {reihen}."
- `report.methode.zeitreihe_keine` — "No time aggregation was configured." | "Es wurde keine Zeitaggregation konfiguriert."
- `report.methode.h_datenschutz` — "Data protection" | "Datenschutz"
- `report.methode.datenschutz_text` — "During coding, segment texts (and, where enabled, shortened document context) were transmitted to the following providers: {liste}. Local models (Ollama, mock) process data only on the local machine." | "Bei der Codierung wurden Segmenttexte (und, wo aktiviert, gekürzter Dokumentkontext) an folgende Anbieter übermittelt: {liste}. Lokale Modelle (Ollama, Mock) verarbeiten Daten ausschließlich auf dem lokalen Rechner."
- `report.methode.h_repro` — "Reproducibility" | "Reproduzierbarkeit"
- `report.methode.repro_text` — "Temperature, seed and all model parameters per coder are recorded in the table above and in the project database (coders.params_json). Raw responses as well as config and codebook snapshots are archived under ergebnisse/log/." | "Temperature, Seed und alle Modellparameter pro Codierer sind in der Tabelle oben und in der Projektdatenbank (coders.params_json) festgehalten. Rohantworten sowie Config- und Codebuch-Snapshots sind unter ergebnisse/log/ archiviert."
- `report.methode.repro_ollama` — "Ollama model {name}: digest {digest}, quantization {quant}." | "Ollama-Modell {name}: Digest {digest}, Quantisierung {quant}."
- `report.methode.h_limitationen` — "Limitations" | "Limitationen"
- `report.methode.lim_1` — "LLMs are not perfectly deterministic even at temperature 0; repeated runs can differ slightly. Repetitions (k > 1) make intra-coder consistency measurable." | "LLMs sind auch bei Temperature 0 nicht perfekt deterministisch; wiederholte Läufe können leicht abweichen. Wiederholungen (k > 1) machen Intra-Coder-Konsistenz messbar."
- `report.methode.lim_2` — "Errors of different LLMs are correlated (shared training data and failure modes); agreement between models must not be read as validity." | "Fehler verschiedener LLMs sind korreliert (geteilte Trainingsdaten und Fehlermuster); Übereinstimmung zwischen Modellen darf nicht als Validität gelesen werden."
- `report.methode.lim_3` — "Training-data contamination cannot be ruled out: models may have seen the analyzed texts or commentary about them during training." | "Trainingsdaten-Kontamination ist nicht auszuschließen: Modelle können die untersuchten Texte oder Kommentare dazu im Training gesehen haben."
- `report.methode.lim_4` — "LLM-coded variables carry non-classical measurement error; downstream analyses should account for it (e.g. design-based supervised learning, DSL)." | "LLM-codierte Variablen tragen nicht-klassischen Messfehler; nachgelagerte Analysen sollten ihn berücksichtigen (z. B. design-based supervised learning, DSL)."
- `report.methode.lim_5` — "API-hosted models can be changed or shut down without notice; for publication-critical runs prefer open, locally versioned models and keep a validated open-weight backup model." | "API-Modelle können unangekündigt verändert oder abgeschaltet werden; für publikationskritische Läufe offene, lokal versionierte Modelle bevorzugen und ein mitvalidiertes Open-Weight-Backup-Modell pflegen."

**Existing key to UPDATE**
- `cli.review.invalid_stratum` — extend both language texts so the allowed list reads `zufall, dissens, gefiltert` (placeholders unchanged).

---

## 10. Post-review amendments (binding, supersede §1 where they conflict)

Adopted during wave reviews and integration (2026-07-06). All additive.

1. **Methods report gate (§1.8.3):** `render_methods_report` is called when
   `html_reports=True` (same gate + lazy import as the HTML reports);
   `methodenbericht_pfad` is `None` otherwise. (Edited inline in §1.8.)
2. **`SampleResult.n_gefiltert`** — additive field on the draw result (Agent F).
3. **`build_timeseries(..., project_dir: Path | None = None)`** — additive param
   so the external-series merge lives inside `build_timeseries` and the returned
   DataFrame is complete; series are skipped when `project_dir` is None (Agent D).
4. **`run_analyze` additions:** additive `project_dir` keyword; `AnalyzeResult`
   gains `fn_schaetzung`, `zeitreihe_pfad: Path | None`,
   `methodenbericht_pfad: Path | None` (Agent F).
5. **Aggregation basis detail:** the timeseries consensus uses valid LLM codings
   with `repeat_index == 0` — byte-identical to the wide export's `konsens__*`
   columns (Agent D).
6. **Review persistence of `_relevanz`:** via `db.delete_coding` +
   `db.insert_coding` (the existing `save_human_value` validates against the
   codebook and cannot store the reserved variable) (Agent H).
7. **Wizard step 2 default importer = `generic_csv`** (explicit selection;
   index 0 only as fallback) — registering `bundestag_opendata` changed the
   alphabetical order of `available_importers()` (orchestrator decision).
8. **`relevance.make_filter_provider(modell, env, *, force_mock=False)`** —
   module-level factory (monkeypatchable); provider-level failures inside the
   filter wrap `error.coding.llm_call_failed` (no Ollama hint), the outer
   contract error `error.filter.provider` is unchanged (Agent B).
9. **Catalog size:** +92 keys (424 → 516), EN/DE parity enforced by tests.
10. **Ollama metadata probes are independent:** a failing `/api/show` keeps the
    digest from `/api/tags`; total outage yields both `None` (Agent E).
