# kodiak — Milestone M3 Implementation Design

Scope (plan §13.3): blind-coding UI (card flow, §8.6) incl. `notizen` table, HTML document
reports + reliability report incl. confusion matrix & precision/recall/F1 per category
(§8.7/§8.8), `stichprobe_min_n` + warnings (§8.6), pilot mode incl. optional
category-order test (§8.5).

This contract extends `M1_CONTRACT.md` and `M2_CONTRACT.md`. All signatures frozen there
stay frozen; every M3 change to an existing module is **additive** (new functions, new
keyword-only parameters with defaults, new dataclass fields with defaults).

## 0. Cross-cutting conventions (extends M1 §0, M2 §0 — both remain binding)

- **i18n**: every user-facing string (UI, CLI, HTML reports) goes through
  `kodiak.i18n.t(key, **params)`. Keys come exclusively from §9 of this file. If you
  need a key that is not there, list it in your final report (key, EN, DE) — do NOT
  add it to `i18n.py` yourself and do NOT hardcode the string. Reusing an existing
  M1/M2 key with identical meaning is allowed and encouraged (e.g. `ui.common.*`).
- **NOT i18n** (schema/data vocabulary, stays as-is): stratum values
  `zufall`/`dissens`/`gefiltert`, notizen `typ` values `unsicher`/`fund`, CSV column
  names (`segment_id`, `stratum`, `codierer`, …), file names (`pruefliste.csv`,
  `pilotstichprobe.csv`, `reliabilitaet.html`, `reports/`), YAML config keys,
  `coder_group`/`segment_set`/`messniveau` values.
- **HTML reports are self-contained**: inline CSS, inline vanilla JS, no external
  URLs/fonts/CDNs. Jinja2 `autoescape=True` (XSS: segment texts are untrusted).
  Report language = `config.sprache` at generation time (templates receive `t`).
- **Prompt-version integrity**: any change to the *actual* prompt content (e.g. the
  permuted category order of the order test) MUST be persisted as its own
  `prompt_version` (hash over template + the permuted codebook YAML). Never reuse a
  prompt_version id for a differing prompt. Codings under non-active prompt versions
  are automatically excluded from `analyze`/export (M1 mechanism) — that is exactly
  how order-test codings stay diagnostic.
- **Blindness**: `kodiak/ui/review.py` must never query, import, or display anything
  derived from LLM codings (no model names, no labels, no dissent info, no stratum).
- **Streamlit only under `app.py` + `kodiak/ui/`**; core modules never import it.
  `kodiak/reports.py` imports jinja2, never streamlit.
- **No new dependencies** (jinja2 ≥ 3.1 is already in requirements.txt).
- **Threads**: UI background workers never touch streamlit (M2 pattern:
  `dashboard._start_code_thread` + polled plain dict).
- German UI copy: du-form, sentence case, no exclamation marks.
- Tests assert EN reference output or `t("key", ...)`; German only in dedicated
  language-switch tests.
- **Parallel-wave note**: your wave may build against contract signatures of a module
  another agent is writing *in the same wave*. Code against this contract, never edit
  the other agent's files; if your test run fails only because the peer module isn't
  finished yet, note it in your report — the wave gate runs the full suite.

## 1. `kodiak/db.py` — `notizen` table + additive helpers (Wave 1, agent DATA)

### 1.1 Schema addition (append to `SCHEMA_SQL`, verbatim)

```sql
CREATE TABLE IF NOT EXISTS notizen (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id INTEGER NOT NULL REFERENCES segments(id),
    coder_id INTEGER NOT NULL REFERENCES coders(id),
    typ TEXT NOT NULL CHECK (typ IN ('unsicher','fund')),
    text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
```

**Migration**: automatic and additive. `init_schema()` runs on every DB open
(`cli.py:86`, `ui/state.py:142`) and uses `CREATE TABLE IF NOT EXISTS`, so existing
`projekt.db` files gain the table on next open. No existing table/column is touched.
(Orchestrator logs the migration note in `ENTSCHEIDUNGEN.md` at completion.)

### 1.2 New methods (all additive, all writes under `self._lock`)

```python
def add_notiz(self, *, segment_id: int, coder_id: int, typ: str, text: str = "") -> int
    # typ not in ("unsicher","fund") -> raise DatenbankFehler(t("error.db.notiz_typ", typ=typ))
    # before hitting the CHECK constraint. Returns new id.
def list_notizen(self, *, segment_id: int | None = None, coder_id: int | None = None,
                 typ: str | None = None) -> list[sqlite3.Row]
    # AND-combined optional filters; ORDER BY id DESC.
def delete_notiz(self, notiz_id: int) -> bool          # True if a row was deleted
def update_rationale(self, *, segment_id: int, coder_id: int,
                     prompt_version_id: int, rationale: str | None) -> int
    # UPDATE codings SET rationale=? WHERE segment_id/coder_id/prompt_version_id match
    # AND repeat_index=0; returns number of rows updated.
def codings_by_coder(self, *, coder_id: int, prompt_version_id: int) -> list[sqlite3.Row]
    # all codings rows of this coder under this pv (any validity), repeat_index=0.
def codings_for_document(self, *, document_id: int, prompt_version_id: int) -> list[sqlite3.Row]
    # codings JOIN segments ON codings.segment_id=segments.id JOIN coders,
    # WHERE segments.document_id=? AND codings.prompt_version_id=? AND repeat_index=0
    # (valid AND invalid rows). Columns: all codings.*, segments.position,
    # segments.char_start, segments.char_end, segments.text AS segment_text,
    # coders.name AS coder_name, coders.type AS coder_type.
    # ORDER BY segments.position, coders.name, codings.variable.
```

## 2. `kodiak/reliability.py` — confusion matrix + P/R/F1 (Wave 1, agent DATA)

Plain-`Sequence[Mapping]` input like `build_matrix` (unit-testable without DB).
Matrices are `list[list[int]]` (JSON/Jinja-friendly, no numpy in templates).

```python
@dataclass
class KategorieMetrik:
    kategorie: str                 # category value string (codebook order)
    precision: float | None        # None when denominator 0 (undefined, rendered "–")
    recall: float | None
    f1: float | None
    support: int                   # reference (row) count

@dataclass
class ConfusionResult:
    variable: str
    ref_label: str                 # display label of the reference side (caller-provided, localized)
    pred_coder_id: int
    pred_coder_name: str
    categories: list[str]          # Variable.erlaubte_werte_str() order
    matrix: list[list[int]]        # rows = reference, cols = prediction, counts
    n_pairs: int
    accuracy: float | None         # trace/n_pairs, None if n_pairs == 0
    per_category: list[KategorieMetrik]

def confusion_matrix(codings: Sequence[Mapping], *, variable: str,
                     ref_coder_ids: list[int], pred_coder_id: int,
                     categories: list[str], ref_label: str, pred_coder_name: str,
                     segment_ids: set[int] | None = None) -> ConfusionResult | None:
    # Filter: valid==1, repeat_index==0, variable match, segment in segment_ids (if given).
    # For each segment where the pred coder has a value: one observation per ref coder
    # that also has a value on that segment (several humans -> several pairs; that IS
    # the pairing rule, document it in the docstring). Values not in `categories`
    # -> raise ValueError (dev invariant, same policy as build_matrix).
    # Returns None when zero pairs.

def precision_recall_f1(matrix: list[list[int]], categories: list[str]
                        ) -> tuple[list[KategorieMetrik], float | None]:
    # per category c (index i): tp = matrix[i][i]; colsum = sum(row[i] for row);
    # rowsum = sum(matrix[i]); precision = tp/colsum if colsum else None;
    # recall = tp/rowsum if rowsum else None;
    # f1 = 2pr/(p+r) if p is not None and r is not None and (p+r) > 0 else None;
    # support = rowsum. accuracy = trace/n if n else None.

def confusion_report(db: "Database", codebuch: "Codebuch", *, prompt_version_id: int,
                     ref_coder_ids: list[int], pred_coder_ids: list[int],
                     segment_ids: set[int] | None, ref_label: str) -> list[ConfusionResult]:
    # for each variable x pred coder: confusion_matrix over
    # db.codings_for_reliability(prompt_version_id=..., variable=..., coder_types=None,
    # segment_ids=...); pred_coder_name from db.get_coder. Skip None results.
```

## 3. `kodiak/config.py` — `stichprobe_min_n` + codebook permutation (Wave 1, agent CONFIG)

### 3.1 `PruefungConfig` (additive field — this un-rejects the plan-§6.1 key)

```python
stichprobe_min_n: int = 0     # 0 = inactive; sample size = max(percentage draw, this)
# validator: >= 0 else KonfigurationsFehler with t("error.config.stichprobe_min_n")
```

### 3.2 Codebook permutation helper (used by the order test)

```python
def permute_codebuch(codebuch: Codebuch, *, seed: int) -> Codebuch:
    # Deep copy (model_copy(deep=True)). For every variable with typ == "nominal" and
    # len(kategorien) >= 2: shuffle kategorien with random.Random(f"{seed}:{variable.name}");
    # if the shuffle equals the original order, rotate left by 1 (guaranteed difference).
    # Ordinal variables untouched (plan §8.5: order is meaningful, stays fixed).
    # Returns the new Codebuch; caller serializes via existing dump_codebuch_yaml().
```

### 3.3 `examples/beispiel_config.yaml`

Add under `pruefung:` (keeps the example sample size at 5 → no integration-test churn):

```yaml
  stichprobe_min_n: 5   # gezogen wird das Maximum aus Prozent- und Absolutvorgabe
```

## 4. `kodiak/coding.py` — subset coding (Wave 1, agent CODING)

Additive keyword-only parameter, default preserves behavior:

```python
def run_coding(..., segment_ids: set[int] | None = None) -> dict[str, dict]
def build_worklist(..., segment_ids: set[int] | None = None) -> list[WorkItem]
    # None -> all segments (unchanged). Otherwise only segments whose id is in the set.
```

`run_coding` forwards the parameter to `build_worklist`. Everything else (resume via
UNIQUE, force_mock identity, provider handling) unchanged.

## 5. `kodiak/workflow.py` + `kodiak/cli.py` (Wave 2, agent WORKFLOW)

The M1 sampling/import code moves from `cli.py` into `workflow.py` (UI and CLI share
it); `cmd_review` becomes a thin adapter with identical CLI behavior and flags.
`REVIEW_SEED = 12345` becomes a public module constant in `workflow.py`.

### 5.1 Review sampling & CSV path

```python
@dataclass
class ReviewItem:
    segment_id: int
    stratum: str                    # "zufall" | "dissens"

@dataclass
class SampleResult:
    items: list[ReviewItem]
    path: Path                      # ergebnisse/pruefliste.csv
    n_zufall: int
    n_dissens: int
    warnings: list[str]             # localized, display-ready

def draw_review_sample(db: Database, config: Config, codebuch: Codebuch, *,
                       ergebnisse: Path, seed: int = REVIEW_SEED) -> SampleResult:
    # Existing M1 logic (Hare apportionment over month strata, dissent extra rows,
    # pruefliste.csv columns unchanged) EXTENDED by stichprobe_min_n:
    #   N = count_segments; k_pct = round(N*pct/100), min 1 if pct > 0
    #   k = min(N, max(k_pct, config.pruefung.stichprobe_min_n))
    #   k == 0 -> raise KodiakError(t("error.workflow.stichprobe_leer"))
    # Warnings (append in this order):
    #   - per variable, if k // len(var.kategorien) < 20:
    #       t("workflow.review.warn_small_cells", variable=..., n=k,
    #         erwartet=k // len(var.kategorien), kategorien=len(var.kategorien))
    #   - if stichprobe_min_n > N: t("workflow.review.warn_min_n_capped", min_n=..., n=N)
    #   - if len(db.list_coders(type="human")) < 2: t("workflow.review.warn_few_humans")

def load_review_sample(ergebnisse: Path) -> list[ReviewItem]:
    # read pruefliste.csv; missing file -> KodiakError(t("error.workflow.keine_pruefliste",
    # path=...)). Unknown stratum values abort (M1 amendment 9 behavior preserved).

def import_review_csv(db: Database, config: Config, codebuch: Codebuch, *, path: Path,
                      codierer: str | None, ersetzen: bool, codebuch_raw: str
                      ) -> tuple[int, int]:
    # moved _import_pruefliste, behavior byte-identical (validate-all-then-write,
    # atomic, returns (written, skipped)).
```

### 5.2 Blind-coding support (consumed by `ui/review.py`)

```python
@dataclass
class ReviewState:
    coder_id: int
    order: list[int]                # randomized segment ids for this coder (stable)
    done: set[int]                  # segment ids fully coded by this coder
    total: int

def start_review(db: Database, codebuch: Codebuch, *, coder_name: str,
                 items: list[ReviewItem], prompt_version_id: int,
                 seed: int = REVIEW_SEED) -> ReviewState:
    # coder_id = db.get_or_create_coder(type="human", name=coder_name)
    # order = [i.segment_id for i in items] shuffled with random.Random(f"{seed}:{coder_name}")
    #   -> same coder always sees the same order (pause/resume across sessions).
    # done = segments having a valid coding by this coder for EVERY codebook variable
    #   (from db.codings_by_coder). Strata are mixed into one order; the UI never shows them.

def review_run_id(db: Database, *, coder_id: int, prompt_version_id: int) -> int:
    # Singleton container run per (coder, pv) for interactive codings: find an existing
    # run of this coder+pv whose stats_json contains {"quelle": "blind-ui"}; else
    # create_run + finish_run(status="ok", stats={"quelle": "blind-ui"}) immediately
    # and return its id. Runs are never left status='running' (M1 amendment 8).

def save_human_value(db: Database, codebuch: Codebuch, *, coder_id: int, run_id: int,
                     prompt_version_id: int, segment_id: int, variable: str,
                     value: str) -> None:
    # value not in that variable's erlaubte werte -> KodiakError(
    #   t("error.workflow.wert_unzulaessig", wert=value, variable=variable)).
    # delete_coding(...) then insert_coding(valid=True, quotes=[], rationale=None,
    # raw_response="", error=None, repeat_index=0)  -> re-click corrections just work.

def save_segment_comment(db: Database, *, coder_id: int, prompt_version_id: int,
                         segment_id: int, comment: str | None) -> int:
    # -> db.update_rationale (comment lands on all of this coder's codings for the
    # segment, per plan §8.6 "Kommentar -> codings.rationale des Human-Coders").
```

### 5.3 Pilot mode (plan §8.5)

```python
@dataclass
class VerteilungsVergleich:            # order-test row, per nominal variable x coder
    variable: str
    coder_name: str
    kategorien: list[str]
    anteil_original: list[float]        # share of valid codings per category, active pv
    anteil_permutiert: list[float]      # same under the permuted pv
    max_verschiebung: float             # max abs difference (0..1)

@dataclass
class DissensFall:
    segment_id: int
    text: str
    codings: dict[str, dict[str, tuple[str | None, str]]]
        # variable -> coder_name -> (value, begruendung); valid codings only
    variablen_mit_dissens: list[str]    # >= 2 distinct valid values among LLM coders

@dataclass
class PilotResult:
    sample_ids: list[int]
    prompt_version_id: int
    stats: dict[str, dict]              # run_coding stats per model
    report: ReliabilityReport           # scope="diagnostic", coder_group="llm", sample only
    confusion: list[ConfusionResult]    # pairwise model x model on the sample (consistency!)
    dissens: list[DissensFall]
    order_test: list[VerteilungsVergleich] | None   # None unless reihenfolge_test ran
    order_test_uebersprungen: str | None            # localized info, or None
    paused: bool

def draw_pilot_sample(db: Database, *, n: int, ergebnisse: Path,
                      seed: int = REVIEW_SEED) -> list[int]:
    # If ergebnisse/pilotstichprobe.csv exists (single column segment_id): reuse it
    # (resume; a repeated pilot after codebook edits re-codes the SAME segments —
    # that is the point of piloting). Else: simple random sample of min(n, N) segment
    # ids via random.Random(seed), write the CSV, return ids. No segments ->
    # KodiakError (reuse the existing no-segments error key from M1 if present,
    # else t("error.workflow.stichprobe_leer")).

def run_pilot(db: Database, config: Config, codebuch: Codebuch, *, codebuch_raw: str,
              env: Mapping[str, str], ergebnisse: Path, n: int = 30,
              reihenfolge_test: bool = False, force_mock: bool = False,
              progress: Callable[[CodingProgress], None] | None = None) -> PilotResult:
    # 1) pv = ensure_prompt_version(db, codebuch_raw); ids = draw_pilot_sample(...)
    # 2) stats = run_coding(..., prompt_version_id=pv, segment_ids=set(ids),
    #        progress=progress, force_mock=force_mock); paused like run_code.
    # 3) report = reliability_report(db, codebuch, prompt_version_id=pv,
    #        segment_ids=set(ids), coder_types=["llm"], scope="diagnostic")
    # 4) llm_ids = coder ids of type "llm" WITH >= 1 valid coding on the sample under pv.
    #    confusion: for each unordered pair (a, b) of llm_ids and each variable:
    #    confusion_matrix(ref=[a], pred=b, ref_label=name_a, ...) — model x model
    #    consistency, never labeled validity.
    # 5) dissens: sample segments where any variable has >= 2 distinct valid values
    #    among LLM coders; build DissensFall from db rows (values + begruendung).
    # 6) order test (only if reihenfolge_test):
    #    - no nominal variable with >= 2 categories -> order_test=None,
    #      order_test_uebersprungen = t("workflow.pilot.order_skipped")
    #    - else: permutiert = permute_codebuch(codebuch, seed=seed)
    #      yaml2 = dump_codebuch_yaml(permutiert)
    #      pv2 = db.get_or_create_prompt_version(hash=prompt_version_hash(
    #            render_template_text(), yaml2), template_text=render_template_text(),
    #            codebook_yaml=yaml2)          # separate pv -> auto-excluded everywhere
    #      run_coding(codebuch=permutiert, prompt_version_id=pv2, segment_ids=set(ids), ...)
    #      per nominal variable x coder: category shares of valid codings under pv vs pv2
    #      (sample ids only) -> VerteilungsVergleich (kategorien in ACTIVE codebook order).
```

### 5.4 `run_analyze` extension (additive)

```python
@dataclass
class AnalyzeResult:            # existing fields unchanged, NEW fields with defaults:
    confusion: list[ConfusionResult] = field(default_factory=list)
    report_html: Path | None = None            # ergebnisse/reliabilitaet.html
    document_reports: list[Path] = field(default_factory=list)

def run_analyze(..., html_reports: bool = True) -> AnalyzeResult
```

After the existing JSON/export steps:

1. **Confusion** (only when human codings exist under the analyzed pv AND `zufall_ids`
   exist — same condition as the reportable human block):
   `confusion_report(db, codebuch, prompt_version_id=pv, ref_coder_ids=<human coder ids
   with codings>, pred_coder_ids=<llm coder ids with codings>, segment_ids=zufall_ids,
   ref_label=t("report.mensch"))`.
2. **Warning** (append to `warnings`): exactly one human coder has codings →
   `t("workflow.analyze.warn_few_humans")`.
3. **HTML reports** (only if `html_reports`): build `reports.ReliabilityBlock` list from
   the existing report tuples — `titel` via `t("report.block.llm", bereich=...)` /
   `t("report.block.llm_diagnostisch")` / `t("report.block.mensch_llm")`, with
   `hinweis=t("report.block.hinweis_konsistenz")` on every LLM-only block, `None` on the
   human block; `bereich` from the block's segment scope:
   `t("report.bereich.zufallsstichprobe")` when a random sample restricted it, else
   `t("report.bereich.gesamter_korpus")`. Then:
   `report_html = reports.render_reliability_report(...)` and
   `document_reports = reports.render_all_document_reports(...)`.
   `fn_hint = bool(config.relevanzfilter and config.relevanzfilter.aktiv)` (no
   false-negative estimate can exist before M4 → AC#12 hint).

### 5.5 `kodiak/cli.py`

- **New subcommand** `pilot`: shared project options + `--n` (int, default 30,
  help `cli.args.pilot_n`), `--reihenfolge-test` (flag, help `cli.args.reihenfolge_test`),
  `--mock` (reuse existing mock help key). Subcommand help: `cli.args.pilot`.
  `cmd_pilot`: progress callback like `cmd_code`; prints sample line
  (`cli.pilot.sample`), per-model stats (reuse the `cmd_code` stats rendering),
  diagnostic alpha table under heading `cli.pilot.konsistenz_titel` (same table
  rendering as analyze), dissent count (`cli.pilot.dissens`), order-test block
  (heading `cli.pilot.order_titel`, one line per VerteilungsVergleich via
  `cli.pilot.order_zeile` with shift in percentage points, 1 decimal) or the
  skipped-info, closing hint `cli.pilot.hinweis`. Exit 1 when paused (like `code`).
- **`review`**: same flags/behavior, now delegating to §5.1 functions; prints
  `SampleResult.warnings` to stderr after the existing success line.
- **`analyze`**: additionally prints, when confusion results exist, heading
  `cli.analyze.confusion_titel` + one line per result (`cli.analyze.confusion_zeile`,
  accuracy 3 decimals); and when HTML reports were written:
  `cli.analyze.reports` (reliabilitaet.html path, document-report count, reports dir).
- Update the module docstring / parser description command list to
  `import|segment|code|pilot|review|analyze`.

## 6. `kodiak/reports.py` + `templates/` (Wave 2, agent REPORTS)

```python
_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

@dataclass
class ReliabilityBlock:
    titel: str                     # already localized (built by workflow)
    hinweis: str | None            # localized consistency disclaimer or None
    report: ReliabilityReport

def slugify(value: str, *, max_len: int = 60) -> str:
    # lowercase; every char not [a-z0-9_-] -> "-"; collapse runs; strip "-";
    # truncate to max_len; empty result -> "dokument".

def render_document_report(db: Database, config: Config, codebuch: Codebuch, *,
                           document_id: int, prompt_version_id: int,
                           out_dir: Path) -> Path:
    # writes out_dir / "reports" / f"{document_id:04d}_{slugify(source_id)}.html"
    # (mkdir parents). Data: document row, its segments (ordered by position),
    # db.codings_for_document(...), coder list derived from those rows.

def render_all_document_reports(db: Database, config: Config, codebuch: Codebuch, *,
                                prompt_version_id: int, out_dir: Path) -> list[Path]:
    # every document that has >= 1 coding under pv (any validity), ordered by id.

def render_reliability_report(*, config: Config, codebuch: Codebuch,
                              blocks: list[ReliabilityBlock],
                              confusion: list[ConfusionResult],
                              coder_stats: list[Mapping],   # rows of coding_stats_by_coder
                              n_segments: int, prompt_version_hash: str,
                              warnings: list[str], fn_hint: bool,
                              out_path: Path) -> Path:
    # out_path is the full file path (ergebnisse/reliabilitaet.html).
```

Jinja2: `Environment(loader=FileSystemLoader(_TEMPLATES_DIR), autoescape=True,
trim_blocks=True, lstrip_blocks=True)`. Template context always includes `t` (the
i18n function) — templates call `{{ t("report.…") }}` directly; `set_language` is NOT
called by reports (caller's `config.sprache` is already applied by CLI/UI; pass
nothing language-specific).

### 6.1 `templates/report_dokument.html.j2` — binding design

- Head: `<title>` = document title; inline CSS only. Header block: document title,
  date (or `t("report.ohne_datum")`), `source_id`, project name, short pv hash
  (first 8 chars), generation timestamp (ISO, minutes), kodiak footer note.
- Controls: `<select id="coder">` (all coders having codings on this document, label
  `"{name} ({type})"` with type via `report.typ.llm`/`report.typ.human`) and
  `<select id="variable">` (codebook variables). Default: first coder, first variable.
- Full document text (`white-space: pre-wrap`). Segments rendered as
  `<span class="segment" id="seg-{position}" data-k-{coder_id}-{variable}="{farbe}">`
  using `char_start`/`char_end` over the document text (gaps between segments render
  as plain text). Only **valid** codings color; each span holds one data attribute per
  (coder, variable) that has a valid coding.
- Coloring: `Kategorie.farbe` if set, else default palette by category index:
  `["#4E79A7","#F28E2B","#E15759","#76B7B2","#59A14F","#EDC948","#B07AA1","#FF9DA7","#9C755F","#BAB0AC"]`
  (cycle if more). Background uses the color + 40% alpha (append `"66"` to 7-char hex);
  invalid/missing → no background.
- Inline JS (~15 lines): on select change, iterate `.segment` spans and set
  `style.background` from `data-k-{coder}-{variable}` or clear it. No frameworks.
- Legend (`report.legende`): per variable, category label + color chip.
- Below the text, section `report.codierungen_titel`: per segment (heading
  `t("report.segment", position=...)`, linked to `#seg-{position}`) a compact list of
  ALL its codings: coder name + type, variable, value label (category label, not raw
  value), validity badge (`report.invalid_badge` + `report.invalid_grund` with
  `error` text for invalid rows), quotes (`report.beleg`, each quote in `<mark>`),
  rationale (`report.begruendung`). This is where quotes are highlighted — in-text
  quote-marking is deliberately NOT attempted (overlapping marks across coders are
  brittle; decision logged).
- Footer: `report.blind_hinweis` + `report.erklaerung`.

### 6.2 `templates/report_reliabilitaet.html.j2` — binding design

Static (no JS). Sections in order:

1. Header: `t("report.titel_reliabilitaet")`, project name, generation timestamp,
   pv hash (8), `t("report.n_segmente")`: n.
2. Warnings box (if `warnings`): heading `report.warnungen`, one line each.
3. If `fn_hint`: highlighted box `report.fn_hinweis` (AC#12).
4. Per `ReliabilityBlock`: `<h2>{titel}</h2>`, optional `<p class="note">{hinweis}</p>`,
   table per variable — columns `report.spalte.variable|alpha|ci|prozent|n_units|
   n_coders|messniveau`; alpha/CI 3 decimals, `None` → "–"; then per variable the
   pairwise matrix (`report.paarmatrix`) with coder names, 2 decimals.
5. Confusion section: if `confusion` empty → info box `report.keine_human`. Else
   heading `report.konfusion_titel`, intro `report.konfusion_intro`; per
   ConfusionResult: `<h3>{pred_coder_name} — {variable}</h3>`, matrix table (row
   header = `ref_label`, column header = pred coder name; category labels on both
   axes), `report.accuracy`: 3 decimals + `report.n_paare`: n, then the per-category
   table (`report.spalte.kategorie|precision|recall|f1|support`, 3 decimals, None → "–").
6. Coder stats table (`report.invalid_titel`): columns `report.spalte.coder|typ|
   n_valid|n_invalid|quote`; invalid share = n_invalid/(n_valid+n_invalid), 1 decimal %.
7. Footer: `report.erklaerung`.

## 7. UI (Waves 2–3)

### 7.1 `kodiak/ui/state.py` additions (Wave 2, agent FOUNDATION)

```python
_LABELS_KEY = "labels_gesehen"
def mark_labels_seen() -> None      # st.session_state[_LABELS_KEY] = True
def labels_were_seen() -> bool      # .get(_LABELS_KEY, False)
```

### 7.2 `app.py` (Wave 2, agent FOUNDATION)

Three new pages, same lazy-wrapper + `KodiakError`-guard pattern as M2:
`_page_pilot` → `kodiak.ui.pilot.render(paths)`, `_page_review` →
`kodiak.ui.review.render(paths)`, `_page_results` → `kodiak.ui.results.render(paths)`.
Titles: `t("ui.pages.pilot")`, `t("ui.pages.review")`, `t("ui.pages.results")`.
Nav order (project open): dashboard, pilot, review, results, settings — wizard-first
logic unchanged. The wrapped modules arrive in Wave 3: wrappers are lazy, the default
page renders without them; do not test their page content.

### 7.3 `kodiak/ui/dashboard.py` + `kodiak/ui/forms.py` (Wave 2, agent FOUNDATION)

- `_card_code`: when `ergebnisse/pilotstichprobe.csv` does not exist AND no codings
  exist yet → `st.info(t("ui.dashboard.code.pilot_hinweis"))` (plan §8.5 strong
  recommendation; no hard gate).
- `_card_review`: replace the M2 CLI-hint stub: show
  `t("ui.dashboard.review.status", n=<human codings count under latest pv>,
  k=<human coder count>)` and a `st.page_link`/link-button
  `t("ui.dashboard.review.zur_seite")` to the review page. Keep the CSV path mention
  (existing `m3_hint` key may be removed from use; leave the catalog entry alone).
- `_card_analyze`: add caption `t("ui.dashboard.analyze.reports_hinweis")`.
- `forms.pruefung_form`: add `st.number_input` for `stichprobe_min_n` (label
  `ui.wizard.step6.min_n`, help `ui.wizard.step6.min_n_help`, min 0, step 1) wired
  into the returned Config. Wizard step 6 and settings inherit it automatically.

### 7.4 `kodiak/ui/review.py` (Wave 3, agent REVIEW-UI) — binding UX (plan §8.6)

`def render(paths: ProjectPaths) -> None` — the guided card flow:

1. Load config/codebuch via `state.load_config_safe`/`load_codebuch_safe` (on error:
   `st.error(str(e))`, stop). `codebuch_raw = paths.codebuch.read_text(encoding="utf-8")`;
   `pv = workflow.ensure_prompt_version(db, codebuch_raw)`.
2. If `state.labels_were_seen()`: `st.warning(t("ui.review.warn_blind"))` (always shown
   at top while the flag is set; coding stays possible — the rule is per-segment and
   enforced socially, see docs/methode.md).
3. Sample: `workflow.load_review_sample(paths.ergebnisse)`; on missing →
   `st.info(t("ui.review.keine_pruefliste"))` + button `t("ui.review.ziehen")` →
   `draw_review_sample(...)`, then `st.success(t("ui.review.gezogen", ...))`, every
   `SampleResult.warnings` entry via `st.warning`, `st.rerun()`. When a sample exists,
   show `st.caption(t("ui.review.redraw_hint", path=...))` inside an expander — no
   redraw button (CSV deletion is the deliberate manual gesture).
4. Coder start screen (until started): selectbox `t("ui.review.coder_label")` over
   existing human coder names + free-text `t("ui.review.coder_neu")`; button
   `t("ui.review.start")` → session keys `review_coder` (name), `review_pos` (index).
   `ReviewState` via `workflow.start_review`; initial `review_pos` = first index in
   `order` not in `done` (all done → completion screen).
5. Card: `st.progress(len(done)/total)` + `t("ui.review.fortschritt", done=..., total=...)`;
   `t("ui.review.segment_pos", i=pos+1, total=total)`. Expander
   `t("ui.review.kontext")` (collapsed): document title, date, ±500 chars of document
   text around the segment (segment itself marked bold). Then the segment text,
   prominent (styled `st.markdown` container, larger font, `pre-wrap`).
6. Variables in codebook order. The **active variable** = first without a saved value
   for this segment/coder. Its category buttons are labeled `"{shortcut} · {label}"`;
   all other variables' buttons show plain `"{label}"`. Shortcut: ordinal → the
   category `wert` string; nominal → position 1..9. Every button:
   `help=<category definition>` (hover per plan), `type="primary"` on the currently
   saved value. Click → `save_human_value(...)` (+ `review_run_id`) → if the segment
   is now complete: advance `review_pos` to the next not-done index,
   `st.toast(t("ui.review.saved"))`; `st.rerun()`.
7. Keyboard shortcuts: `st.components.v1.html` (height 0) with a keydown listener on
   `parent.document` that finds a button whose trimmed text starts with `"{key} · "`
   and clicks it (only the active variable carries prefixes → unambiguous). Caption
   `t("ui.review.tastatur")`. Best-effort; mouse always works.
8. Notes area below the buttons: `st.text_area` `t("ui.review.kommentar")` prefilled
   with the existing rationale + button `t("ui.review.kommentar_speichern")` →
   `save_segment_comment` → `st.toast(t("ui.review.kommentar_gespeichert"))`.
   Checkbox `t("ui.review.unsicher")` reflecting an existing `unsicher` notiz for
   (segment, coder); toggle on → `add_notiz(typ="unsicher")`, off → `delete_notiz`.
   `st.text_input` `t("ui.review.fund_label")` + button `t("ui.review.fund_senden")`
   → `add_notiz(typ="fund", text=...)` → toast `t("ui.review.fund_gespeichert")`;
   existing `fund` notes listed with per-note delete button (`t("ui.review.notiz_loeschen")`).
9. Nav row: `t("ui.review.zurueck")` / `t("ui.review.weiter")` move `review_pos`
   within bounds (corrections + late notes on earlier segments). Completion screen
   when `done == total`: `st.success(t("ui.review.fertig", total=total))`.
10. Sidebar (permanent codebook): heading `t("ui.review.codebuch_titel")`; one
    expander per variable (first expanded): variable description, then per category
    `**{label}** ({wert})`, definition, `t("ui.review.abgrenzung")`: text,
    `t("ui.review.beispiele_pos")`/`t("ui.review.beispiele_neg")` lists when present.
11. **Never** query LLM codings, model names, stratum, or dissent info anywhere.

### 7.5 `kodiak/ui/pilot.py` (Wave 3, agent PILOT-UI)

`def render(paths: ProjectPaths) -> None`:

- `st.info(t("ui.pilot.intro"))`. Inputs: `st.number_input` `t("ui.pilot.n_label")`
  (min 1, default 30), `st.checkbox` `t("ui.pilot.order_label")`
  (help `ui.pilot.order_help`), start button `t("ui.pilot.start")`.
- Run in a background thread exactly like `dashboard._start_code_thread` (worker calls
  `workflow.run_pilot`, never touches streamlit; progress dict polled;
  `t("ui.pilot.laeuft")` + reuse of the dashboard progress rendering). `PilotResult`
  into session state on completion; errors re-raised into an `st.error`.
- Results (rendering them calls `state.mark_labels_seen()`):
  - per-model stats line `t("ui.pilot.stats", modell=..., ok=..., invalid=...)`;
  - `<h3>` `t("ui.pilot.konsistenz")` + note `t("report.block.hinweis_konsistenz")`;
    alpha table per variable (alpha/CI/%agreement, 3 decimals, None → "–");
  - `t("ui.pilot.konfusion")`: selectbox `t("ui.pilot.paar_label")` over
    `(pred_coder_name, ref_label, variable)` triples → matrix as `st.dataframe`;
  - `t("ui.pilot.dissens_titel")`: `t("ui.pilot.kein_dissens")` when empty; else per
    DissensFall an expander (segment text, first 120 chars as label) with the full
    text and a table variable × coder → "value — begruendung", dissent variables bold;
  - order test: `t("ui.pilot.order_titel")` table (kategorie shares original vs
    permuted via `ui.pilot.order_spalte_*`, shift in %-points 1 decimal) or
    `st.info(result.order_test_uebersprungen)`;
  - `st.info(t("ui.pilot.naechste_schritte"))`.

### 7.6 `kodiak/ui/results.py` (Wave 3, agent PILOT-UI)

`def render(paths: ProjectPaths) -> None`:

- `state.mark_labels_seen()` on every render (this page exposes model labels).
- `st.info(t("ui.results.intro"))`. Button `t("ui.results.generieren")` → with
  `st.spinner`: open db, `workflow.run_analyze(..., html_reports=True)`;
  warnings → `st.warning` each; `st.success(t("ui.results.erzeugt", dir=...))`.
  `KodiakError` → `st.error(str(e))`.
- File list (`t("ui.results.dateien")`): `reliabilitaet.html`, `reliabilitaet.json`,
  `datensatz*.csv`, `pruefliste.csv`, `reports/*.html` — for each existing file a row
  with name, size, and `st.download_button` (`t("ui.results.download")`,
  `file.read_bytes()`). Empty → `st.info(t("ui.results.leer"))`.
  `st.caption` with the on-disk `ergebnisse` path.

## 8. Waves & file ownership (disjoint per agent)

| Wave | Agent | Owns (exclusive) |
|---|---|---|
| 1 | I18N | `kodiak/i18n.py`, `tests/test_i18n.py` |
| 1 | DATA | `kodiak/db.py`, `kodiak/reliability.py`, `tests/test_db.py`, `tests/test_reliability.py` |
| 1 | CONFIG | `kodiak/config.py`, `tests/test_config.py`, `examples/beispiel_config.yaml` |
| 1 | CODING | `kodiak/coding.py`, `tests/test_coding.py` |
| 2 | WORKFLOW | `kodiak/workflow.py`, `kodiak/cli.py`, `tests/test_workflow.py`, `tests/test_integration.py` |
| 2 | REPORTS | `kodiak/reports.py`, `templates/report_dokument.html.j2`, `templates/report_reliabilitaet.html.j2`, `tests/test_reports.py` |
| 2 | FOUNDATION | `app.py`, `kodiak/ui/state.py`, `kodiak/ui/dashboard.py`, `kodiak/ui/forms.py`, `tests/test_ui_state.py`, `tests/test_ui_dashboard.py`, `tests/test_ui_wizard.py`, `tests/test_app.py` |
| 3 | REVIEW-UI | `kodiak/ui/review.py`, `tests/test_ui_review.py` |
| 3 | PILOT-UI | `kodiak/ui/pilot.py`, `kodiak/ui/results.py`, `tests/test_ui_pilot.py`, `tests/test_ui_results.py` |
| 4 | INTEGRATION | full `pytest`, CLI e2e mock run on `examples/` (incl. pilot + order test + review import + reports), headless `streamlit run` check; may only edit `tests/test_integration.py` in coordination with the orchestrator |

Wave gates: after each wave the orchestrator reviews all diffs against this contract;
a subagent runs the full `pytest`; failures go back to the owning agent (SendMessage,
not a new spawn). `tests/test_prompts.py`, `tests/test_export.py`,
`tests/test_segmenter.py`, importer tests: owned by nobody in M3 — any agent breaking
them must revert the cause.

## 9. Binding i18n catalog entries (EN reference / DE) — Wave 1, agent I18N

Format: `key` → EN | DE. Placeholders are `str.format` names and must match between
languages. If an M1/M2 key with identical meaning already exists, do not duplicate it —
note the mapping in your report instead (later briefings will be adjusted).

### 9.1 Errors & workflow warnings

- `error.db.notiz_typ` → "Invalid note type: {typ} (allowed: unsicher, fund)." | "Ungültiger Notiz-Typ: {typ} (erlaubt: unsicher, fund)."
- `error.config.stichprobe_min_n` → "stichprobe_min_n must be 0 or greater." | "stichprobe_min_n muss 0 oder größer sein."
- `error.workflow.keine_pruefliste` → "No review list found at {path}. Draw a sample first (blind-coding page, or CLI: review)." | "Keine Prüfliste unter {path} gefunden. Ziehe zuerst eine Stichprobe (Seite Blindcodierung, oder CLI: review)."
- `error.workflow.stichprobe_leer` → "Sample size is 0 — set stichprobe_prozent or stichprobe_min_n in config.yaml." | "Die Stichprobengröße ist 0 — setze stichprobe_prozent oder stichprobe_min_n in der config.yaml."
- `error.workflow.wert_unzulaessig` → "Value {wert} is not allowed for variable {variable}." | "Wert {wert} ist für Variable {variable} nicht zulässig."
- `workflow.review.warn_small_cells` → "Variable {variable}: a random sample of {n} yields about {erwartet} cases per category ({kategorien} categories) — fewer than 20. Consider raising stichprobe_min_n." | "Variable {variable}: eine Zufallsstichprobe von {n} ergibt voraussichtlich {erwartet} Fälle pro Kategorie ({kategorien} Kategorien) — weniger als 20. Erwäge, stichprobe_min_n zu erhöhen."
- `workflow.review.warn_min_n_capped` → "stichprobe_min_n ({min_n}) exceeds the number of segments ({n}) — the sample contains every segment." | "stichprobe_min_n ({min_n}) übersteigt die Zahl der Segmente ({n}) — die Stichprobe enthält alle Segmente."
- `workflow.review.warn_few_humans` → "Fewer than two human coders are registered. Human×LLM reliability from a single coder is possible but weaker to interpret." | "Es sind weniger als zwei menschliche Codierer registriert. Mensch×LLM-Reliabilität von nur einer Person ist möglich, aber schwächer interpretierbar."
- `workflow.analyze.warn_few_humans` → "Human codings come from a single coder — reportable, but weaker to interpret than multiple human coders." | "Die Human-Codierungen stammen von einer einzelnen Person — berichtbar, aber schwächer interpretierbar als mehrere menschliche Codierer."
- `workflow.pilot.order_skipped` → "Category-order test skipped: the codebook has no nominal variable with at least two categories (for ordinal scales the order is meaningful and stays fixed)." | "Reihenfolge-Test übersprungen: das Codebuch enthält keine nominale Variable mit mindestens zwei Kategorien (bei Ordinalskalen ist die Reihenfolge bedeutsam und bleibt fix)."

### 9.2 CLI

- `cli.args.pilot` → "Run a pilot round on a small random sample (recommended before full coding)." | "Pilotrunde auf einer kleinen Zufallsstichprobe ausführen (empfohlen vor der Vollcodierung)."
- `cli.args.pilot_n` → "Pilot sample size (default 30)." | "Stichprobengröße für den Pilot (Standard 30)."
- `cli.args.reihenfolge_test` → "Additionally code the pilot sample with permuted category order (nominal variables only, diagnostic)." | "Pilotsample zusätzlich mit permutierter Kategorien-Reihenfolge codieren (nur nominale Variablen, diagnostisch)."
- `cli.pilot.sample` → "Pilot sample: {n} segments ({path})." | "Pilotstichprobe: {n} Segmente ({path})."
- `cli.pilot.konsistenz_titel` → "Consistency between models (diagnostic, pilot sample)" | "Konsistenz zwischen Modellen (diagnostisch, Pilotstichprobe)"
- `cli.pilot.dissens` → "{n} segments with disagreement between the models." | "{n} Segmente mit Dissens zwischen den Modellen."
- `cli.pilot.order_titel` → "Category-order test (diagnostic)" | "Reihenfolge-Test (diagnostisch)"
- `cli.pilot.order_zeile` → "{variable} / {coder}: max shift {shift} percentage points." | "{variable} / {coder}: maximale Verschiebung {shift} Prozentpunkte."
- `cli.pilot.hinweis` → "Review the dissent cases, sharpen the codebook (distinction rules), then repeat the pilot. Start full coding only afterwards." | "Sichte die Dissens-Fälle, schärfe das Codebuch (Abgrenzungsregeln) und wiederhole den Pilot. Starte die Vollcodierung erst danach."
- `cli.analyze.confusion_titel` → "Confusion vs. human codings (random sample)" | "Konfusion gegen Human-Codierungen (Zufallsstichprobe)"
- `cli.analyze.confusion_zeile` → "{coder} / {variable}: accuracy {accuracy}, n={n}." | "{coder} / {variable}: Trefferquote {accuracy}, n={n}."
- `cli.analyze.reports` → "HTML reports: {reliab} plus {n} document report(s) in {dir}." | "HTML-Berichte: {reliab} sowie {n} Dokumentbericht(e) in {dir}."

### 9.3 Reports (both templates)

- `report.titel_reliabilitaet` → "Reliability report" | "Reliabilitätsbericht"
- `report.titel_dokument` → "Document report" | "Dokumentbericht"
- `report.projekt` → "Project" | "Projekt"
- `report.erstellt` → "Generated" | "Erstellt"
- `report.prompt_version` → "Prompt version" | "Prompt-Version"
- `report.n_segmente` → "Segments" | "Segmente"
- `report.ohne_datum` → "no date" | "ohne Datum"
- `report.quelle` → "Source" | "Quelle"
- `report.warnungen` → "Warnings" | "Warnungen"
- `report.mensch` → "Human" | "Mensch"
- `report.typ.llm` → "LLM" | "LLM"
- `report.typ.human` → "human" | "Mensch"
- `report.block.mensch_llm` → "Human×LLM (primary reportable metric, random sample)" | "Mensch×LLM (primäre berichtbare Kennzahl, Zufallsstichprobe)"
- `report.block.llm` → "Consistency between models ({bereich})" | "Konsistenz zwischen Modellen ({bereich})"
- `report.block.llm_diagnostisch` → "Consistency between models (random sample + dissent cases, diagnostic)" | "Konsistenz zwischen Modellen (Zufallsstichprobe + Dissens-Fälle, diagnostisch)"
- `report.bereich.zufallsstichprobe` → "random sample" | "Zufallsstichprobe"
- `report.bereich.gesamter_korpus` → "entire corpus" | "gesamter Korpus"
- `report.block.hinweis_konsistenz` → "Agreement between LLMs is reported as consistency between models — it is no evidence of validity or reliability (correlated errors)." | "Übereinstimmung zwischen LLMs wird als Konsistenz zwischen Modellen ausgewiesen — sie ist kein Validitäts- oder Reliabilitätsnachweis (korrelierte Fehler)."
- `report.spalte.variable` → "Variable" | "Variable"
- `report.spalte.alpha` → "Alpha" | "Alpha"
- `report.spalte.ci` → "95% CI" | "95%-KI"
- `report.spalte.prozent` → "% agreement" | "%-Übereinstimmung"
- `report.spalte.n_units` → "Units" | "Einheiten"
- `report.spalte.n_coders` → "Coders" | "Codierer"
- `report.spalte.messniveau` → "Level" | "Messniveau"
- `report.paarmatrix` → "Pairwise alpha" | "Paarweises Alpha"
- `report.konfusion_titel` → "Confusion matrices and precision/recall/F1 (model vs. human, random sample)" | "Konfusionsmatrizen und Precision/Recall/F1 (Modell vs. Mensch, Zufallsstichprobe)"
- `report.konfusion_intro` → "The primary reportable metric is Human×LLM on the random sample. Rows: human reference. Columns: model prediction." | "Die primäre berichtbare Kennzahl ist Mensch×LLM auf der Zufallsstichprobe. Zeilen: menschliche Referenz. Spalten: Modell-Vorhersage."
- `report.keine_human` → "No human codings yet — Human×LLM, confusion matrices and precision/recall/F1 appear here once the random sample has been coded manually." | "Noch keine Human-Codierungen — Mensch×LLM, Konfusionsmatrizen und Precision/Recall/F1 erscheinen hier, sobald die Zufallsstichprobe manuell codiert wurde."
- `report.spalte.kategorie` → "Category" | "Kategorie"
- `report.spalte.precision` → "Precision" | "Precision"
- `report.spalte.recall` → "Recall" | "Recall"
- `report.spalte.f1` → "F1" | "F1"
- `report.spalte.support` → "Support (reference)" | "Fälle (Referenz)"
- `report.accuracy` → "Accuracy" | "Trefferquote"
- `report.n_paare` → "Pairs" | "Paare"
- `report.fn_hinweis` → "The relevance filter is enabled, but no false-negative estimate exists yet (stratum 'gefiltert'). Until it does, filtered-out segments are an unmonitored blind spot." | "Der Relevanzfilter ist aktiviert, aber es liegt noch keine False-Negative-Schätzung vor (Stratum ‚gefiltert‘). Bis dahin sind verworfene Segmente ein unkontrollierter blinder Fleck."
- `report.invalid_titel` → "Valid and invalid codings per coder" | "Gültige und ungültige Codierungen pro Codierer"
- `report.spalte.coder` → "Coder" | "Codierer"
- `report.spalte.typ` → "Type" | "Typ"
- `report.spalte.n_valid` → "Valid" | "Gültig"
- `report.spalte.n_invalid` → "Invalid" | "Ungültig"
- `report.spalte.quote` → "Invalid share" | "Invalid-Quote"
- `report.legende` → "Legend" | "Legende"
- `report.coder_auswahl` → "Coder" | "Codierer"
- `report.variable_auswahl` → "Variable" | "Variable"
- `report.codierungen_titel` → "Codings per segment" | "Codierungen pro Segment"
- `report.segment` → "Segment {position}" | "Segment {position}"
- `report.beleg` → "Quotes" | "Belege"
- `report.begruendung` → "Rationale" | "Begründung"
- `report.invalid_badge` → "invalid" | "ungültig"
- `report.invalid_grund` → "Reason" | "Grund"
- `report.blind_hinweis` → "Blindness rule: whoever has seen the model labels of a segment must not blind-code that segment anymore (see docs/methode.md)." | "Blindheits-Regel: Wer die Modell-Labels eines Segments gesehen hat, codiert dieses Segment nicht mehr blind (siehe docs/methode.md)."
- `report.erklaerung` → "Reportable values come from the random sample only; dissent-based analyses are diagnostic. Generated by kodiak." | "Berichtbare Werte stammen ausschließlich aus der Zufallsstichprobe; Dissens-Analysen sind diagnostisch. Erzeugt von kodiak."

### 9.4 Pages & dashboard/wizard additions

- `ui.pages.pilot` → "Pilot" | "Pilot"
- `ui.pages.review` → "Blind coding" | "Blindcodierung"
- `ui.pages.results` → "Results" | "Ergebnisse"
- `ui.dashboard.code.pilot_hinweis` → "No pilot run yet — a pilot round on a small sample is strongly recommended before full coding (page 'Pilot')." | "Noch kein Pilot durchgeführt — vor der Vollcodierung ist eine Pilotrunde auf einer kleinen Stichprobe dringend empfohlen (Seite ‚Pilot‘)."
- `ui.dashboard.review.status` → "{n} human codings by {k} coder(s)." | "{n} Human-Codierungen von {k} Codierer(n)."
- `ui.dashboard.review.zur_seite` → "Open blind coding" | "Blindcodierung öffnen"
- `ui.dashboard.analyze.reports_hinweis` → "Also writes reliabilitaet.html and document reports (page 'Results')." | "Schreibt auch reliabilitaet.html und Dokumentberichte (Seite ‚Ergebnisse‘)."
- `ui.wizard.step6.min_n` → "Minimum sample size (absolute)" | "Mindest-Stichprobengröße (absolut)"
- `ui.wizard.step6.min_n_help` → "The sample is the maximum of the percentage draw and this absolute number. Aim for at least 20 expected cases per category." | "Gezogen wird das Maximum aus Prozentwert und dieser absoluten Zahl. Ziel: mindestens 20 erwartete Fälle pro Kategorie."

### 9.5 Blind-coding page (`ui.review.*`)

- `ui.review.titel` → "Blind coding" | "Blindcodierung"
- `ui.review.intro` → "Code the drawn sample without seeing any model output. One segment per card; pick one category per variable." | "Codiere die gezogene Stichprobe, ohne Modell-Ausgaben zu sehen. Ein Segment pro Karte; wähle je Variable eine Kategorie."
- `ui.review.warn_blind` → "You viewed model labels in this session (pilot or results). Segments whose model labels you have seen must not be blind-coded anymore (docs/methode.md)." | "Du hast in dieser Sitzung Modell-Labels gesehen (Pilot oder Ergebnisse). Segmente, deren Modell-Labels du gesehen hast, dürfen nicht mehr blind codiert werden (docs/methode.md)."
- `ui.review.keine_pruefliste` → "No sample drawn yet." | "Noch keine Stichprobe gezogen."
- `ui.review.ziehen` → "Draw sample" | "Stichprobe ziehen"
- `ui.review.gezogen` → "Sample drawn: {n_zufall} random + {n_dissens} dissent segments ({path})." | "Stichprobe gezogen: {n_zufall} Zufalls- + {n_dissens} Dissens-Segmente ({path})."
- `ui.review.redraw_hint` → "A sample already exists. To redraw, delete {path} — only before anyone has coded." | "Es existiert bereits eine Stichprobe. Zum Neuziehen lösche {path} — nur bevor jemand codiert hat."
- `ui.review.coder_label` → "Who is coding?" | "Wer codiert?"
- `ui.review.coder_neu` → "New coder name" | "Neuer Codierername"
- `ui.review.start` → "Start coding" | "Codierung starten"
- `ui.review.fortschritt` → "{done} of {total} segments coded" | "{done} von {total} Segmenten codiert"
- `ui.review.segment_pos` → "Segment {i} of {total}" | "Segment {i} von {total}"
- `ui.review.kontext` → "Document context" | "Dokumentkontext"
- `ui.review.tastatur` → "Keyboard: press the highlighted key to pick a category for the current variable." | "Tastatur: Drücke die hervorgehobene Taste, um für die aktuelle Variable eine Kategorie zu wählen."
- `ui.review.saved` → "Saved — next segment." | "Gespeichert — nächstes Segment."
- `ui.review.kommentar` → "Comment (optional)" | "Kommentar (optional)"
- `ui.review.kommentar_speichern` → "Save comment" | "Kommentar speichern"
- `ui.review.kommentar_gespeichert` → "Comment saved." | "Kommentar gespeichert."
- `ui.review.unsicher` → "Mark as uncertain" | "Als unsicher markieren"
- `ui.review.fund_label` → "Report a find (relevant passage outside the sample)" | "Fund melden (relevante Stelle außerhalb der Stichprobe)"
- `ui.review.fund_senden` → "Report find" | "Fund melden"
- `ui.review.fund_gespeichert` → "Find saved." | "Fund gespeichert."
- `ui.review.notiz_loeschen` → "Delete" | "Löschen"
- `ui.review.zurueck` → "Back" | "Zurück"
- `ui.review.weiter` → "Next" | "Weiter"
- `ui.review.fertig` → "All {total} segments coded — thank you. Run the analysis to compute Human×LLM reliability." | "Alle {total} Segmente codiert — danke. Führe die Auswertung aus, um die Mensch×LLM-Reliabilität zu berechnen."
- `ui.review.codebuch_titel` → "Codebook" | "Codebuch"
- `ui.review.abgrenzung` → "Distinction" | "Abgrenzung"
- `ui.review.beispiele_pos` → "Positive examples" | "Positive Beispiele"
- `ui.review.beispiele_neg` → "Negative examples" | "Negative Beispiele"

### 9.6 Pilot & results pages (`ui.pilot.*`, `ui.results.*`)

- `ui.pilot.intro` → "Strongly recommended before full coding: code a small random sample with all models, inspect the disagreements, sharpen the codebook, repeat. Codebook changes create a new prompt version; pilot codings under the current version count toward the full run (resume)." | "Vor der Vollcodierung dringend empfohlen: Codiere eine kleine Zufallsstichprobe mit allen Modellen, sichte die Dissens-Fälle, schärfe das Codebuch, wiederhole. Codebuch-Änderungen erzeugen eine neue Prompt-Version; Pilot-Codierungen unter der aktuellen Version zählen für den Volllauf (Resume)."
- `ui.pilot.n_label` → "Sample size" | "Stichprobengröße"
- `ui.pilot.order_label` → "Category-order test (nominal variables, diagnostic)" | "Reihenfolge-Test (nominale Variablen, diagnostisch)"
- `ui.pilot.order_help` → "Codes the sample a second time with permuted category order and shows distribution shifts (position bias). Never enters analyses." | "Codiert die Stichprobe ein zweites Mal mit permutierter Kategorien-Reihenfolge und zeigt Verteilungsverschiebungen (Positions-Bias). Fließt nie in Auswertungen ein."
- `ui.pilot.start` → "Start pilot" | "Pilot starten"
- `ui.pilot.laeuft` → "Pilot running…" | "Pilot läuft…"
- `ui.pilot.stats` → "{modell}: {ok} valid, {invalid} invalid" | "{modell}: {ok} gültig, {invalid} ungültig"
- `ui.pilot.konsistenz` → "Consistency between models (diagnostic)" | "Konsistenz zwischen Modellen (diagnostisch)"
- `ui.pilot.konfusion` → "Confusion between two models" | "Konfusion zwischen zwei Modellen"
- `ui.pilot.paar_label` → "Model pair" | "Modellpaar"
- `ui.pilot.dissens_titel` → "Dissent cases" | "Dissens-Fälle"
- `ui.pilot.kein_dissens` → "No disagreements in this sample." | "Keine Dissens-Fälle in dieser Stichprobe."
- `ui.pilot.order_titel` → "Category-order test" | "Reihenfolge-Test"
- `ui.pilot.order_spalte_original` → "Share (original)" | "Anteil (original)"
- `ui.pilot.order_spalte_permutiert` → "Share (permuted)" | "Anteil (permutiert)"
- `ui.pilot.order_spalte_shift` → "Max shift" | "Max. Verschiebung"
- `ui.pilot.naechste_schritte` → "Next: sharpen the distinction rules in the codebook for the dissent cases, then repeat the pilot. Start full coding from the dashboard afterwards." | "Als Nächstes: Schärfe im Codebuch die Abgrenzungsregeln für die Dissens-Fälle und wiederhole den Pilot. Starte danach die Vollcodierung im Dashboard."
- `ui.results.intro` → "Generate and download reports and exports. Opening reports reveals model labels — mind the blindness rule." | "Erzeuge und lade Berichte und Exporte herunter. Berichte zeigen Modell-Labels — beachte die Blindheits-Regel."
- `ui.results.generieren` → "Run analysis and generate reports" | "Auswertung ausführen und Berichte erzeugen"
- `ui.results.erzeugt` → "Analysis finished. Files in {dir}." | "Auswertung abgeschlossen. Dateien in {dir}."
- `ui.results.leer` → "No results yet — run the analysis first." | "Noch keine Ergebnisse — führe zuerst die Auswertung aus."
- `ui.results.dateien` → "Files" | "Dateien"
- `ui.results.download` → "Download" | "Herunterladen"

## 10. Test plan per module

### `test_db.py` (add)
- notizen: add/list (filters, order), delete, invalid typ raises localized DatenbankFehler;
  table auto-appears on an existing pre-M3 DB file after `init_schema()` (create a DB
  with the old DDL minus notizen, reopen, assert usable).
- `update_rationale` (hits only matching rows / repeat_index 0; returns count).
- `codings_by_coder`, `codings_for_document` (columns present, ordering, both validities).

### `test_reliability.py` (add)
- `precision_recall_f1` against a hand-computed 3×3 case (exact fractions), zero
  denominators → None, support values, accuracy.
- `confusion_matrix`: pairing with 2 ref coders (two pairs per segment), segment_ids
  restriction, invalid/repeat rows excluded, unknown value raises ValueError, empty → None.
- `confusion_report`: per variable × pred coder over a mini in-memory DB.

### `test_config.py` (add)
- `stichprobe_min_n`: default 0, accepts plan value, negative → localized error;
  YAML with the key now loads (was rejected in M2).
- `permute_codebuch`: deterministic for fixed seed; ordinal order untouched; nominal
  order guaranteed different; original object unmodified; dump→parse round-trip valid.

### `test_coding.py` (add)
- `build_worklist(segment_ids=...)` filters; `run_coding(segment_ids=...)` codes only
  the subset (mock); a later full `run_coding` fills exactly the complement (resume).

### `test_i18n.py`
- Existing invariants (EN/DE key parity, placeholder parity) automatically cover the
  new keys; add a count/prefix sanity check for `ui.review.`, `ui.pilot.`, `report.`.

### `test_workflow.py` (add)
- `draw_review_sample`: max(prozent, min_n) sizes incl. cap at N; k==0 raises; warning
  triggers (small cells per variable, min_n capped, few humans); pruefliste.csv format
  unchanged; determinism.
- `load_review_sample` / missing file error / bad stratum aborts.
- `start_review`: deterministic per-coder order, differs between coder names (pick a
  pair of names where it does), `done` reflects complete-across-all-variables only.
- `save_human_value`: valid insert, re-click replaces, invalid value localized error.
- `save_segment_comment` + notizen round-trip via workflow-level usage.
- `review_run_id`: singleton per (coder, pv); never leaves a running run.
- pilot: `draw_pilot_sample` (persist + reuse), `run_pilot` with mock (stats, diagnostic
  report scope, pairwise confusion present with ≥2 mock models, dissent detection);
  order test: creates second prompt_version with different hash, order-test codings
  invisible to `run_analyze`/export; nominal-free codebook → skipped info.
- `run_analyze`: confusion populated only with human codings + zufall sample; few-humans
  warning; `html_reports=False` writes no HTML; with True writes reliabilitaet.html +
  document reports (existence only — content is test_reports' job).

### `test_reports.py` (new)
- Mini in-memory project (Database + hand-inserted rows): both renderers produce files;
  document report contains segment texts (escaped), coder names, category colors
  (custom farbe + palette fallback), select controls, per-segment codings with quotes
  in `<mark>`, invalid badge; reliability report contains block titles, alpha values
  (3 decimals), "–" for None, confusion matrix numbers, P/R/F1 values, fn_hint box
  toggling, keine_human box when confusion empty, coder stats.
- `slugify` cases (umlauts, spaces, empty, overlong).
- Language: `sprache: de` config renders German strings, `en` English.
- Autoescape: segment text containing `<script>` appears escaped.
- Self-containment: rendered HTML contains no `http://`/`https://` references.

### UI tests (`AppTest`, M2 patterns)
- `test_ui_state.py`: labels-seen flag helpers.
- `test_ui_dashboard.py`: pilot hint appears without pilotstichprobe.csv and vanishes
  with it; review card shows status + page link.
- `test_ui_wizard.py`: step 6 exposes min_n input, persists to config.
- `test_ui_review.py`: draw-sample flow; coder start; card shows segment text +
  category buttons; click saves human coding to DB; auto-advance; comment saved to
  rationale; unsicher/fund create notizen rows; completion screen; warn_blind shown
  when flag set; NO LLM coder name appears anywhere in the rendered page (explicit
  negative assertion with a distinctive model name).
- `test_ui_pilot.py` / `test_ui_results.py`: render without project errors; pilot run
  with mock via direct workflow monkeypatch or a tiny project (keep runtime sane);
  results page lists files after a generated analysis and marks labels seen.

### `test_integration.py` (Wave 2 WORKFLOW extends; Wave 4 verifies)
End-to-end on a tmp project from `examples/`: init → import → segment →
`pilot --mock --reihenfolge-test --n 10` (asserts: pilotstichprobe.csv, two prompt
versions, diagnostic output, order-test codings excluded from export) → `code --mock`
(resume fills complement; pilot codings not re-coded) → `review` (pruefliste respects
min_n) → fill CSV programmatically for 2 human coders → `review --import-datei` →
`analyze` (reliabilitaet.json + html, confusion in stdout, document reports written,
datensatz.csv quotes still literal) → notizen table usable. Plus: DB from a pre-M3
schema gains notizen on open (migration).

## 11. Acceptance criteria mapping & decisions to log

Plan §15 items touched by M3: #2 (outputs incl. reliabilitaet.html + reports/), #10
(already M1; unchanged wording in analyze), #11 (confusion + P/R/F1 per category per
model vs. human random sample — reliability report), #12 (fn_hint when
relevanzfilter.aktiv and no estimate), #13 (all new strings via catalog, EN/DE).

## 12. Post-review amendments (binding, supersede earlier sections where they conflict)

Adopted during wave gates (2026-07-06):

1. **Empty-sample error refined (§5.1)**: `draw_review_sample` raises
   `error.workflow.stichprobe_leer` only when the draw is entirely empty — `k == 0`
   AND no dissent rows. A dissent-only Prüfliste (`stichprobe_prozent: 0` +
   `dissens_faelle_einschliessen: true`) remains valid (M1 regression F2). The
   per-variable small-cells warnings are suppressed when `k == 0`.
2. **Comment survives corrections (§5.2)**: `save_human_value` carries the existing
   row's `rationale` over to the replacement insert (first-time picks stay `None`).
3. **Draw-confirmation flash (§7.4 step 3)**: success + warnings after drawing a
   sample are stashed in a one-shot session flash and rendered after the `st.rerun()`
   (literal spec would render them into a discarded tree).
4. **Nav keeps the wizard (§7.2)**: project-open nav is dashboard, pilot, review,
   results, wizard, settings (M2 §5.1 keeps the wizard registered at all times).
5. **i18n dedupes**: `ui.review.zurueck`/`ui.review.weiter` are NOT in the catalog —
   use `ui.common.back`/`ui.common.next`.
6. **Mehrfachnennung helper added to M3 scope** (decision log 2026-07-05 "folgt M3"):
   `codebuch_form` gains an expander that appends one binary ja/nein nominal variable
   per listed category to the codebook YAML draft (keys `ui.wizard.step4.mehrfach_*`;
   empty definitions, no auto-save, duplicate names skipped).
7. **`ProjectPaths` field naming**: the codebook path attribute is `codebuch_yaml`
   (contract prose that says `paths.codebuch` means that attribute).

Decisions the orchestrator logs in `ENTSCHEIDUNGEN.md` at completion:
1. `notizen` table added — additive migration via idempotent `init_schema()` on open.
2. Pilot as CLI subcommand `pilot` + UI page; sample persisted in
   `ergebnisse/pilotstichprobe.csv`; pilot codings under the active pv count toward
   the full run (resume) by design.
3. Order test runs under its own prompt_version (permuted codebook YAML hashed) —
   automatically excluded from analyze/export; permutation touches nominal variables only.
4. `stichprobe_min_n` wired: k = min(N, max(k_pct, min_n)); warnings for <20 expected
   cases per category and <2 human coders.
5. Blind-coding UI persists per click; singleton `blind-ui` run per (coder, pv);
   segment comment = rationale on all of the coder's codings for that segment;
   deterministic per-coder segment order; `pruefung.blind` stays accepted but the UI
   flow is always blind in v1 (a non-blind review mode is deliberately not offered).
6. Document reports: switchable coloring per coder/variable; quote highlighting lives
   in the per-segment coding details, not in-text (overlap robustness).
7. Report language = `config.sprache` at generation time.
8. Confusion pairing rule: each (human coding, model coding) pair on a segment is one
   observation; multiple human coders yield multiple pairs.
