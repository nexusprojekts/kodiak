# kodiak — Milestone M1 Implementation Design

Authoritative source: `docs/PROJEKTPLAN.md` (§5 schema, §6 config, §8 workflow, §10 edge cases, §11 tests, §15 acceptance). Conventions: `CLAUDE.md`. This document is the **interface contract**: build strictly to these signatures so modules compile against each other before any single one is finished. All code/identifiers/docstrings in English; user-facing strings in German. `pathlib` only. Pydantic v2.

Absolute repo root in this environment: `/Users/noah/Documents/Claude Code access/kodiak`. All paths below are repo-relative.

---

## 0. Cross-cutting conventions (every agent must honor)

- **Shared dataclasses / models live in exactly one module** and are imported elsewhere: `Document` → `kodiak/importers/base.py`; `Segment` → `kodiak/segmenter.py`; `Config`, `Codebuch`, `Variable`, `Kategorie`, `ModellConfig`, `ProjectPaths` → `kodiak/config.py`; `Prompt` → `kodiak/prompts.py`. Never redefine these.
- **Custom exceptions** all subclass one base `KodiakError(Exception)` defined in `kodiak/config.py` (imported everywhere). German `str()` message. Concrete subclasses named below.
- **Dates are `str | None`** in ISO `YYYY-MM-DD` form end-to-end (never `datetime.date` past the importer boundary). `None` must survive import → DB → export unchanged (AC#8).
- **`value` column is always TEXT.** Ordinal values are stored as the decimal string of the int (`"2"`); nominal as the category string (`"migration_asyl"`). Casting back to int for ordinal happens only in `reliability.py` and `export.consensus`.
- **numpy** is available transitively via pandas; `reliability.py` may `import numpy as np`.
- No `pyarrow` — Parquet export is **out of scope** for M1 (stub raising `NotImplementedError` with German "erst ab M5", or simply omit).

---

## 1. Interface contracts per module

### 1.1 `kodiak/config.py` — pydantic models + loaders + path resolution

Pydantic v2. YAML keys are German; the reserved word `import` needs an alias.

```python
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from typing import Any, Literal

class KodiakError(Exception): ...
class KonfigurationsFehler(KodiakError): ...      # friendly German config errors

# ---------- config.yaml ----------
class ProjektConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    beschreibung: str | None = None

class ImportConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    importer: str                                  # registry key, e.g. "generic_csv"
    params: dict[str, Any] = Field(default_factory=dict)

class SegmentierungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategie: Literal["ganzer_text", "absaetze", "regex", "zusammenhaengend"] = "ganzer_text"
    min_zeichen: int = 200
    regex: str | None = None                       # trennmuster, required iff strategie == "regex"

    @model_validator(mode="after")
    def _regex_required(self): ...                 # raise if strategie=="regex" and regex is None

class RelevanzfilterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    aktiv: bool = False
    methode: Literal["schlagwoerter", "llm", "beides"] | None = None
    schlagwoerter: list[str] = Field(default_factory=list)
    modell: str | None = None
    # M1: only validated, not executed (relevance filter is M4). Default aktiv=false.

class ModellConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str                                      # unique coder name
    provider: Literal["openai_compatible", "ollama", "anthropic", "mock"]
    modell_id: str | None = None                   # required unless provider=="mock"
    base_url: str | None = None
    key_env: str | None = None                     # name of env var holding the API key
    temperature: float = 0.0
    max_parallel: int = 4
    max_tokens: int | None = None
    preis_prompt_eur_pro_1k: float | None = None   # optional, for cost estimation
    preis_completion_eur_pro_1k: float | None = None
    aktiv: bool = True

    @model_validator(mode="after")
    def _modell_id_required(self): ...             # modell_id required unless provider=="mock"

class CodierungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wiederholungen: int = 1                         # k; >=1
    dokument_kontext: bool = False
    kostenlimit_eur: float | None = None

class PruefungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stichprobe_prozent: float = 0.0
    dissens_faelle_einschliessen: bool = False
    blind: bool = True

class ExterneReiheConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    datei: str
    name: str

class AuswertungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zeiteinheit: Literal["keine", "woche", "monat", "quartal", "jahr"] = "keine"
    datumsfeld: str | None = None
    externe_reihen: list[ExterneReiheConfig] = Field(default_factory=list)
    # M1: aggregation/time series NOT executed (M4); only validated.

class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    projekt: ProjektConfig
    import_: ImportConfig = Field(alias="import")
    segmentierung: SegmentierungConfig = Field(default_factory=SegmentierungConfig)
    relevanzfilter: RelevanzfilterConfig = Field(default_factory=RelevanzfilterConfig)
    modelle: list[ModellConfig]
    codierung: CodierungConfig = Field(default_factory=CodierungConfig)
    pruefung: PruefungConfig = Field(default_factory=PruefungConfig)
    auswertung: AuswertungConfig = Field(default_factory=AuswertungConfig)

    def aktive_modelle(self) -> list[ModellConfig]: ...   # [m for m in modelle if m.aktiv]
```

```python
# ---------- codebuch.yaml ----------
class Beispiele(BaseModel):
    model_config = ConfigDict(extra="forbid")
    positiv: list[str] = Field(default_factory=list)
    negativ: list[str] = Field(default_factory=list)

class Kategorie(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wert: int | str                                # ordinal→int, nominal→str
    label: str
    farbe: str | None = None
    definition: str | None = None
    abgrenzung: str | None = None
    beispiele: Beispiele = Field(default_factory=Beispiele)

class Variable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    typ: Literal["nominal", "ordinal"]
    beschreibung: str | None = None
    kategorien: list[Kategorie]

    # accept shorthand list[str] (plan §6.2: `kategorien: [migration_asyl, ...]`)
    @field_validator("kategorien", mode="before")
    @classmethod
    def _normalize_kategorien(cls, v):
        # str item -> Kategorie(wert=str, label=str)
        ...

    @model_validator(mode="after")
    def _typ_consistency(self):
        # typ=="ordinal": every wert must be int; typ=="nominal": coerce wert to str
        ...

    def erlaubte_werte(self) -> list[int | str]: ...     # [k.wert for k in kategorien]
    def erlaubte_werte_str(self) -> list[str]: ...       # str(w) for validation/DB comparison

class Codebuch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kontext: str = ""
    variablen: list[Variable]

    def variable(self, name: str) -> Variable: ...       # lookup, raise KonfigurationsFehler if unknown
    def variablen_namen(self) -> list[str]: ...
```

**Loaders** (raise `KonfigurationsFehler` with a German message assembled from `pydantic.ValidationError`; a private `_format_pydantic_errors(exc, dateiname) -> str` translates loc/type into sentences like `Fehler in config.yaml: Pflichtfeld 'modelle' fehlt.` / `Unbekanntes Feld 'strategiee' in segmentierung.` / `Ungültiger Wert für segmentierung.strategie – erlaubt: ganzer_text, absaetze, regex, zusammenhaengend.`):

```python
def load_config(path: Path) -> Config
def load_codebuch(path: Path) -> Codebuch
def read_codebuch_raw(path: Path) -> str          # returns file text verbatim (for prompt hash)
```

**Path resolution** (lives here because many modules need it):

```python
from dataclasses import dataclass

@dataclass(frozen=True)
class ProjectPaths:
    root: Path
    config_yaml: Path        # root/config.yaml
    codebuch_yaml: Path      # root/codebuch.yaml
    db: Path                 # root/projekt.db
    eingang: Path            # root/daten/eingang
    extern: Path             # root/daten/extern
    ergebnisse: Path         # root/ergebnisse
    log: Path                # root/ergebnisse/log

def resolve_project_dir(name_or_path: str, *, cwd: Path | None = None) -> Path:
    # if Path(name_or_path) exists as dir OR contains os.sep/"/" -> Path(name_or_path)
    # else -> (cwd or Path.cwd()) / "projekte" / name_or_path
def project_paths(root: Path) -> ProjectPaths

def resolve_data_path(raw: str, project_dir: Path, *, cwd: Path | None = None) -> Path:
    # absolute -> as-is; else try (cwd/raw), then (project_dir/raw); first existing wins;
    # if neither exists raise KonfigurationsFehler listing BOTH tried locations (German).
```

Rationale for `resolve_data_path`: the shipped `examples/beispiel_config.yaml` uses `datei: examples/beispiel_daten.csv` (only resolvable from repo-root cwd), while real projects keep data in `projekte/<name>/daten/eingang`. Trying cwd then project_dir makes both work.

`.env` loading is **not** done here (done in `cli.py`); `config.py` never touches env.

---

### 1.2 `kodiak/db.py` — schema + thread-safe access layer

Schema DDL **verbatim from §5** (do not alter columns/constraints; CLAUDE.md forbids schema changes). Enable pragmas.

```python
import sqlite3, threading, json
from pathlib import Path
from collections.abc import Iterator

SCHEMA_SQL: str            # exactly the §5 tables; created with "IF NOT EXISTS"

class DatenbankFehler(KodiakError): ...

def connect(path: Path) -> sqlite3.Connection:
    # sqlite3.connect(path, check_same_thread=False)
    # row_factory = sqlite3.Row
    # PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000; PRAGMA foreign_keys=ON;

class Database:
    def __init__(self, path: Path):
        self._conn = connect(path)
        self._lock = threading.Lock()          # serializes all writes across ThreadPool workers
    def init_schema(self) -> None              # executescript(SCHEMA_SQL)
    def close(self) -> None

    # ---- documents ----  (dedup on source_id via INSERT OR IGNORE, then SELECT id)
    def insert_document(self, *, source_id: str, title: str | None, date: str | None,
                        text: str, meta: dict) -> int              # returns document id (new or existing)
    def get_document(self, document_id: int) -> sqlite3.Row
    def iter_documents(self) -> Iterator[sqlite3.Row]
    def count_documents(self) -> int

    # ---- segments ----
    def insert_segments(self, document_id: int, segments: "list[Segment]") -> list[int]  # ordered ids
    def get_segment(self, segment_id: int) -> sqlite3.Row
    def iter_segments(self, *, only_relevant: bool = False) -> Iterator[sqlite3.Row]
    # joined view giving document title/date/source_id for prompts + export:
    def iter_segments_with_document(self, *, only_relevant: bool = False) -> Iterator[sqlite3.Row]
    def count_segments(self) -> int

    # ---- coders ----  (identity = (type, name); reuse if present)
    def get_or_create_coder(self, *, type: Literal["llm","human"], name: str,
                            provider: str | None = None, model: str | None = None,
                            params: dict | None = None, active: bool = True) -> int
    def get_coder(self, coder_id: int) -> sqlite3.Row
    def list_coders(self, *, type: str | None = None, active: bool | None = None) -> list[sqlite3.Row]

    # ---- prompt versions ----  (identity = hash)
    def get_or_create_prompt_version(self, *, hash: str, template_text: str,
                                     codebook_yaml: str) -> int
    def latest_prompt_version_id(self) -> int | None      # max(id)

    # ---- runs ----
    def create_run(self, *, coder_id: int, prompt_version_id: int) -> int   # status="running"
    def finish_run(self, run_id: int, *, status: str, stats: dict) -> None   # status ok|stopped|error

    # ---- codings ----  (UNIQUE(segment_id,coder_id,variable,prompt_version_id,repeat_index))
    def insert_coding(self, *, segment_id: int, coder_id: int, run_id: int,
                      prompt_version_id: int, variable: str, value: str | None,
                      quotes: list[str], rationale: str | None, raw_response: str | None,
                      valid: bool, error: str | None, repeat_index: int = 0) -> bool
        # INSERT OR IGNORE under self._lock; returns True if inserted, False if UNIQUE conflict.
    def existing_coding_keys(self, prompt_version_id: int) -> set[tuple[int, int, str, int]]
        # {(segment_id, coder_id, variable, repeat_index)} already present for this pv → worklist diff
    def iter_codings(self, *, prompt_version_id: int | None = None,
                     valid: bool | None = None) -> Iterator[sqlite3.Row]
    def codings_for_reliability(self, *, prompt_version_id: int, variable: str,
                                coder_types: list[str] | None = None,
                                segment_ids: set[int] | None = None) -> list[sqlite3.Row]
        # only valid=1; optionally restrict coder types and segment set; repeat_index handling: default repeat_index=0
```

- All writes go through `self._lock`. Reads are used on the main thread (worklist build, export, reliability); workers only ever call `insert_coding`.
- JSON columns (`meta_json`, `quotes_json`, `params_json`, `stats_json`) serialized with `json.dumps(..., ensure_ascii=False)`; helper `_loads`/`_dumps`.
- `created_at`/`started_at`/`finished_at` = `datetime.now(timezone.utc).isoformat()`.

---

### 1.3 `kodiak/importers/base.py` + `kodiak/importers/__init__.py` — Document + registry

```python
# base.py
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from collections.abc import Iterator

class ImportFehler(KodiakError): ...
class ImporterNichtGefunden(KodiakError): ...

@dataclass
class Document:
    source_id: str
    title: str | None
    date: str | None                    # ISO YYYY-MM-DD or None
    text: str
    meta: dict[str, Any] = field(default_factory=dict)

@runtime_checkable
class Importer(Protocol):
    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]: ...

_REGISTRY: dict[str, type] = {}

def register_importer(name: str):
    # class decorator: _REGISTRY[name] = cls; return cls
    ...

def get_importer(name: str) -> Importer:
    # instantiate _REGISTRY[name](); raise ImporterNichtGefunden with German msg listing
    # sorted(_REGISTRY) if missing.
    ...

def available_importers() -> list[str]: ...
```

```python
# importers/__init__.py
# Import concrete importer modules so their @register_importer runs, then re-export.
from .base import Document, Importer, get_importer, register_importer, available_importers
from . import generic_csv          # noqa: F401  (registers "generic_csv")
# txt_folder / docx_folder / bundestag_opendata are M4/M5 — not imported in M1.
```

---

### 1.4 `kodiak/importers/generic_csv.py`

```python
@register_importer("generic_csv")
class GenericCsvImporter:
    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
        # params schema (validated inline, German errors via ImportFehler):
        #   datei: str  (required)
        #   spalten: {id: str, text: str, datum: str|None, meta: list[str]}  (required id+text)
        # path via config.resolve_data_path(datei, project_dir)
        # read with pandas.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
        # per row:
        #   source_id = str(row[spalten.id])
        #   text = row[spalten.text]; skip (and count) rows with empty/whitespace text
        #   date = _normalize_date(row[spalten.datum]) if datum mapped else None
        #   title = None (or source_id)
        #   meta = {col: row[col] for col in spalten.meta}
```

`_normalize_date(raw: str | None) -> str | None`: empty → None; parse common forms (`YYYY-MM-DD`, `DD.MM.YYYY`) → ISO; unparseable → None (do not crash; date is optional). Uses stdlib `datetime`.

On `examples/beispiel_daten.csv` with `spalten: {id: id, text: text, datum: datum, meta: [quelle]}` → 20 Documents, `date="2024-01-10"…`, `meta={"quelle":"forum"|"kommentar"}`.

---

### 1.5 `kodiak/segmenter.py`

```python
@dataclass
class Segment:
    position: int          # 0-based within its document
    char_start: int        # offset into the ORIGINAL text
    char_end: int          # exclusive; original[char_start:char_end] == text
    text: str

class SegmentierungFehler(KodiakError): ...

def segment(text: str, strategie: str, *, min_zeichen: int = 200,
            regex: str | None = None) -> list[Segment]:
    # ganzer_text  -> [Segment(0, 0, len(text), text)]
    # absaetze     -> split on r"\n\s*\n"; keep exact offsets; merge rule below
    # regex        -> re.finditer of `regex` are separators; segments are the spans BETWEEN them
    # zusammenhaengend -> raise SegmentierungFehler("Strategie 'zusammenhaengend' erst ab v2 verfügbar.")
    # unknown strategie -> SegmentierungFehler (German)
```

**absaetze merge rule** (deterministic): compute paragraph spans `(start,end)` from the original text (offsets are of the non-separator content). Walk paragraphs accumulating a group; while `len(current_group_text.strip()) < min_zeichen` and more paragraphs remain, append the next paragraph to the group. Emit a Segment whose `char_start` = first paragraph's start, `char_end` = last paragraph's end, `text = original[char_start:char_end]`. If the final leftover group is still `< min_zeichen`, merge it into the **previous** emitted segment (extend its `char_end`/`text`). `position` is the emit index 0,1,2,….

Optional long-segment warning helper (edge case §10, no hard fail):
```python
def warne_lange_segmente(segments: list[Segment], *, max_zeichen: int = 24000) -> list[int]:
    # returns positions exceeding max_zeichen (caller logs a German warning). Pure, no I/O.
```

---

### 1.6 `kodiak/prompts.py`

```python
@dataclass
class Prompt:
    system: str
    user: str

SYSTEM_TEMPLATE: str    # module constant: the fixed skeleton with {kontext}/{codebuch}/{schema} slots
SEGMENT_MARKER_START = "=== SEGMENT START ==="
SEGMENT_MARKER_END   = "=== SEGMENT ENDE ==="

def build_system_prompt(codebuch: Codebuch) -> str
    # role sentence ("Du bist ein Codierer in einer wissenschaftlichen Inhaltsanalyse …")
    # + codebuch.kontext + rendered variables: for each Variable name/typ/beschreibung and each
    #   Kategorie wert/label/definition/abgrenzung/beispiele(positiv,negativ)
    # + the forced JSON schema description (German keys).

def build_user_prompt(segment_text: str, *, titel: str | None = None, datum: str | None = None,
                      dokument_kontext: bool = False, umgebung: str | None = None) -> str
    # segment wrapped between SEGMENT_MARKER_START/END (so MockLLM can extract it reliably);
    # if dokument_kontext: prepend Titel/Datum/umgebung block. Always instruct: only quote from
    # inside the segment markers; output the JSON object described in the system prompt.

def build_prompt(codebuch, segment_text, *, dokument_kontext=False, titel=None, datum=None,
                 umgebung=None) -> Prompt

def response_format() -> dict:      # {"type": "json_object"}
    ...

def render_template_text() -> str:  # returns SYSTEM_TEMPLATE (the raw skeleton, no codebook filled in)
def prompt_version_hash(template_text: str, codebook_yaml: str) -> str:
    # sha256((template_text + "\n---\n" + codebook_yaml).encode("utf-8")).hexdigest()
```

Forced JSON contract (German keys, matches §8.4):
```json
{"codierungen": [{"variable": "<name>", "wert": <int|str>,
   "belege": ["wörtliches Zitat aus dem Segment"], "begruendung": "max. 2 Sätze"}]}
```

**Prompt version hashing:** hash the fixed `SYSTEM_TEMPLATE` skeleton (`render_template_text()`) plus the **raw** codebook YAML text (`config.read_codebuch_raw`), NOT a re-serialized dict (re-serialization reorders keys and breaks stability). Store in DB: `template_text = SYSTEM_TEMPLATE`, `codebook_yaml = raw text`. The rendered system prompt is fully reproducible from those two.

---

### 1.7 `kodiak/coding.py` — orchestration, providers, validation, MockLLM

**Validation + normalization**

```python
import unicodedata, re, json, hashlib

class ResponseParseError(KodiakError): ...
class SchluesselFehlt(KodiakError): ...          # env var for key_env not set

_QUOTE_CHARS = "“”„«»‹›‚‘’\"'`´"                  # unified to ASCII "

def normalize_quote(s: str) -> str:
    # 1) unicodedata.normalize("NFC", s)
    # 2) map every char in _QUOTE_CHARS to '"'
    # 3) collapse all whitespace runs -> single space; strip
    # 4) casefold()
    # (used for BOTH the quote and the segment before matching)

def quote_in_segment(quote: str, segment_text: str) -> bool:
    # normalize both. If quote contains "..." or "…": split into fragments, require each fragment
    # to appear in order (rising index) in the normalized segment. Else: plain substring test.

@dataclass
class CodingResult:
    variable: str
    value: str | None            # str form; ordinal stored as str(int)
    quotes: list[str]
    rationale: str | None
    valid: bool
    error: str | None            # German reason when invalid

def parse_response(raw: str) -> dict:
    # json.loads(raw); on failure extract the largest balanced {...} block via a brace scanner
    # and retry json.loads; else raise ResponseParseError.

def validate_codierung(parsed: dict, codebuch: Codebuch, segment_text: str) -> list[CodingResult]:
    # For each variable in codebuch (must be present in parsed["codierungen"]):
    #   (a) schema shape (variable/wert/belege/begruendung present, belege is list[str])
    #   (b) wert in variable.erlaubte_werte_str()  (compare as str)
    #   (c) every quote in belege passes quote_in_segment
    # First failing check -> valid=False + German error; missing variable -> its own invalid result.
```

**Provider abstraction**

```python
@dataclass
class LLMResponse:
    content: str
    tokens_prompt: int | None = None
    tokens_completion: int | None = None

class LLMProvider(Protocol):
    def complete(self, system: str, user: str, *, response_format: dict | None) -> LLMResponse: ...

class LiteLLMProvider:
    def __init__(self, modell: ModellConfig, api_key: str | None): ...
    # model string: openai_compatible -> f"openai/{modell_id}" + api_base=base_url;
    #               ollama            -> f"ollama/{modell_id}";
    #               anthropic         -> f"anthropic/{modell_id}"
    # calls litellm.completion(model=..., messages=[{system},{user}], temperature=..,
    #        max_tokens=.., api_base=.., api_key=.., response_format=response_format)
    # network retries handled by call_with_backoff (below).

class MockLLM:
    def __init__(self, modell: ModellConfig, codebuch: Codebuch): ...
    def complete(self, system, user, *, response_format=None) -> LLMResponse:
        # 1) extract segment text between SEGMENT_MARKER_START/END
        # 2) for each variable: idx = int(sha256((seg+var.name+self.name).digest_hex),16) % len(kats)
        #    -> wert = kategorien[idx].wert
        # 3) beleg = first sentence of segment (split on r"(?<=[.!?])\s") or whole seg if short
        #    (guaranteed literal substring)
        # 4) begruendung = fixed German string
        # returns JSON matching the forced schema. Deterministic; varies per (segment, variable,
        # model name) so different mock coders disagree -> non-trivial alpha.

def make_provider(modell: ModellConfig, codebuch: Codebuch,
                  env: Mapping[str, str]) -> LLMProvider:
    # provider=="mock" -> MockLLM (bypasses litellm entirely)
    # else -> resolve key: if modell.key_env set, api_key=env[key_env] or raise SchluesselFehlt
    #         (German: "API-Schlüssel fehlt: Umgebungsvariable '<key_env>' ist nicht gesetzt …")
    #         ollama needs no key. Return LiteLLMProvider.
```

**Network backoff**

```python
def call_with_backoff(fn: Callable[[], LLMResponse], *, max_attempts: int = 5) -> LLMResponse:
    # retry on retryable litellm exceptions (RateLimitError / APIConnectionError / Timeout /
    # InternalServerError / ServiceUnavailableError, i.e. HTTP 429 or >=500).
    # sleep = min(2**attempt, 30) seconds. Re-raise after max_attempts.
```

**Orchestration**

```python
@dataclass
class WorkItem:
    segment_id: int
    segment_text: str
    titel: str | None
    datum: str | None
    coder_id: int
    modell: ModellConfig
    repeat_index: int
    missing_variables: list[str]          # variables not yet coded for this (seg,coder,pv,repeat)

@dataclass
class CodingProgress:
    modell: str; done: int; total: int; ok: int; invalid: int

def build_worklist(db: Database, *, prompt_version_id: int,
                   coders: list[tuple[int, ModellConfig]], variablen: list[str],
                   wiederholungen: int, only_relevant: bool) -> list[WorkItem]:
    # existing = db.existing_coding_keys(prompt_version_id)
    # for each segment × (coder_id,modell) × repeat in range(k):
    #   missing = [v for v in variablen if (seg,coder,v,repeat) not in existing]
    #   if missing: append WorkItem(..., missing_variables=missing)

def run_coding(db: Database, config: Config, codebuch: Codebuch, *, prompt_version_id: int,
               env: Mapping[str, str], progress: Callable[[CodingProgress], None] | None = None,
               force_mock: bool = False) -> dict[str, dict]:
    # For each active model: get_or_create_coder(type="llm", name, provider, model=modell_id,
    #   params={temperature,...}); create_run(coder_id, prompt_version_id).
    # Build worklist. ThreadPoolExecutor(max_workers=modell.max_parallel) per model.
    # Worker(item): build prompt for its segment; call provider via call_with_backoff;
    #   validate; if any missing variable invalid -> ONE content-retry with an error hint appended
    #   to the user prompt; if still invalid -> valid=False + error.
    #   Then for EACH missing variable: db.insert_coding(... INSERT OR IGNORE ...). Update progress.
    # Cost: accumulate tokens*price (0 for mock); if kostenlimit_eur exceeded -> stop submitting
    #   new items, let running finish, finish_run(status="stopped"). Else finish_run(status="ok").
    # Returns {coder_name: {"n_ok":..,"n_invalid":..,"n_calls":..,"tokens":..,"kosten_eur":..}}.

def estimate_cost(config: Config, codebuch: Codebuch, n_segments: int) -> dict[str, float]:
    # tokens ≈ (len(system)+len(user_avg))/4 * n_segments * k; * price if provided. Mock -> 0.0.
```

Notes: one LLM call codes **all** variables of a segment; results are inserted per-variable with `INSERT OR IGNORE`, so a crash mid-insert is repaired on resume (the re-run only refills the variables that are still missing). The content-retry (max 2 content attempts) is separate from `call_with_backoff` (max 5 network attempts inside each content attempt).

---

### 1.8 `kodiak/reliability.py`

Design decoupled from `db` where possible: functions accept plain sequences of coding dicts/Rows so agents can unit-test without a DB.

```python
import numpy as np, krippendorff
from statistics import mode

@dataclass
class AlphaResult:
    variable: str
    messniveau: str                 # "nominal" | "ordinal"
    alpha: float | None             # None if undefined (e.g. <2 coders / no overlap)
    n_units: int
    n_coders: int
    percent_agreement: float | None
    ci_low: float | None
    ci_high: float | None

def build_matrix(codings: Sequence[Mapping], *, variable: str, coder_ids: list[int],
                 typ: str, categories: list[str] | None = None
                 ) -> tuple[np.ndarray, list[int]]:
    # codings: rows with keys segment_id, coder_id, value (str), variable, valid, repeat_index
    # filter valid==1, variable==variable, repeat_index==0.
    # ordinal -> value cast to int; nominal -> map value via `categories` order to int index
    #            (categories from Variable.erlaubte_werte_str(); unknown -> error).
    # matrix shape (n_coders, n_units); rows=coders (order of coder_ids), cols=segments seen;
    # missing cell = np.nan. Returns (matrix, unit_segment_ids).

def krippendorff_alpha(matrix: np.ndarray, level_of_measurement: str) -> float | None:
    # guard: need >=2 rows and >=1 unit with >=2 non-nan; wrap krippendorff.alpha(
    #   reliability_data=matrix, level_of_measurement=level) in try/except -> None.

def percent_agreement(matrix: np.ndarray) -> float | None:
    # over units with >=2 coders: mean over coder-pairs of (equal ? 1 : 0).

def pairwise_alpha(codings, *, variable, coder_ids, typ, categories=None
                   ) -> dict[tuple[int, int], float | None]:
    # alpha for every 2-coder submatrix.

def bootstrap_ci(matrix: np.ndarray, level: str, *, n: int = 1000, seed: int = 12345,
                 alpha_level: float = 0.05) -> tuple[float | None, float | None]:
    # np.random.default_rng(seed); resample UNITS (columns) with replacement n times;
    # recompute alpha each time (skip None); return (2.5th, 97.5th) percentiles.

@dataclass
class ReliabilityReport:
    per_variable: dict[str, AlphaResult]
    pairwise: dict[str, dict[tuple[int, int], float | None]]
    coder_names: dict[int, str]
    scope: str                        # "reportable" | "diagnostic"
    coder_group: str                  # "llm" | "llm+mensch"

def reliability_report(db: Database, codebuch: Codebuch, *, prompt_version_id: int,
                       segment_ids: set[int] | None, coder_types: list[str],
                       n_bootstrap: int = 1000, seed: int = 12345) -> ReliabilityReport:
    # segment_ids=None -> all; else restrict (used for reportable=random-sample vs diagnostic=+dissent).
    # coder_types=["llm"] for LLM-only; ["llm","human"] for human-vs-LLM combined.
    # For each variable: build_matrix -> alpha (level = variable.typ) + %agreement + bootstrap CI.
```

The **reportable vs diagnostic** and **human vs LLM** separations are enforced by the *caller* (cli.analyze) passing `segment_ids` (random-sample set from `pruefliste.csv`) and `coder_types`. Never label a diagnostic (dissent-inclusive) alpha as reportable (CLAUDE.md "Niemals").

**krippendorff input format (critical):** `reliability_data` is `(coders × units)`, values must be **numeric**, missing = `np.nan`. This is why nominal string categories are encoded to integer indices before the call.

---

### 1.9 `kodiak/export.py`

```python
import pandas as pd
from statistics import median, median_low

def consensus(values: list[str], typ: str) -> tuple[str | None, bool]:
    # nominal: mode; tie among top -> (first_of_tie_sorted, False); single mode -> (mode, True)
    # ordinal: ints = [int(v) for v in values]; m = median(ints);
    #          if m is integer -> (str(int(m)), True); else -> (str(median_low(ints)), False)
    # empty -> (None, False)

def export_long(db: Database, codebuch: Codebuch, *, prompt_version_id: int,
                out_dir: Path) -> Path:
    # ergebnisse/datensatz.csv. One row per coding (valid AND invalid) of latest pv.
    # columns: segment_id, document_id, source_id, position, char_start, char_end,
    #   datum(optional*), coder_name, coder_type, provider, model, variable, value, valid,
    #   belege (quotes joined " || "), begruendung, repeat_index, prompt_version_hash.
    # (*) datum column omitted entirely if every document date is None (AC#8).

def export_wide(db: Database, codebuch: Codebuch, *, prompt_version_id: int,
                out_dir: Path) -> Path:
    # ergebnisse/datensatz_wide.csv. One row per segment (valid codings, repeat_index=0, latest pv).
    # columns: segment_id, document_id, source_id, datum(optional), text,
    #   for each (coder,variable): "<coder_name>__<variable>",
    #   for each variable: "konsens__<variable>", "konsens_eindeutig__<variable>".

def export_all(db: Database, config: Config, codebuch: Codebuch, *, prompt_version_id: int,
               out_dir: Path) -> list[Path]:
    # writes long + wide; returns their paths. (Parquet + zeitreihe.csv are NOT M1.)
```

All CSV writes: `df.to_csv(path, index=False, encoding="utf-8", sep=",")` (pandas default decimal `.`; dates already ISO strings). `out_dir.mkdir(parents=True, exist_ok=True)`.

---

### 1.10 `kodiak/cli.py` — stdlib `argparse`

Decision: **argparse** (requirements has neither typer nor click; do not add deps).

```python
def main(argv: list[str] | None = None) -> int
def build_parser() -> argparse.ArgumentParser
```

Global options on every subcommand: `--projekt <name-or-path>` (required), and optional overrides `--config`, `--codebuch`, `--db`, `--ergebnisse` (default from `ProjectPaths`). `.env` loaded once at start of `main` via `dotenv.load_dotenv()` (searches cwd upward) then also `load_dotenv(project_dir/".env")`.

Subcommands:

- **`init <name>`** — create `projekte/<name>/` tree (`daten/eingang`, `daten/extern`, `ergebnisse`) and copy `examples/beispiel_config.yaml`→`config.yaml`, `examples/beispiel_codebuch.yaml`→`codebuch.yaml` as starters. (Runtime file creation is fine; only *this planning agent* is read-only.)
- **`import --projekt …`** — `load_config`; `get_importer(cfg.import_.importer)`; for each `Document`: `db.insert_document(...)`. Prints `n neu / n übersprungen (dedup)`.
- **`segment --projekt …`** — for each document: `segmenter.segment(text, strategie, min_zeichen, regex)`; `db.insert_segments`. Prints segment count; logs long-segment warnings.
- **`code --projekt … [--mock]`** — `load_config`+`load_codebuch`; `hash = prompt_version_hash(render_template_text(), read_codebuch_raw(path))`; `pv_id = db.get_or_create_prompt_version(...)`; `run_coding(..., force_mock=args.mock)` with a stdout progress callback (`\rModell x: 34/80 (ok 33, invalid 1)`). `--mock` forces every model's provider to `"mock"` (keeps names → inter-coder alpha still computed). This is how the **DoD example run** works without any API.
- **`review --projekt … [--import-datei PATH] [--codierer NAME]`** —
  - without `--import-datei`: draw **stratified random sample** of `stichprobe_prozent`% of segments (stratify by month of `date` if dates exist, else simple random; `random.Random(seed=…)`), plus dissent-case rows if `dissens_faelle_einschliessen` (segments where LLM coders disagree, computed from codings). Write `ergebnisse/pruefliste.csv` with columns: `segment_id, document_id, source_id, datum, text, stratum` (`zufall`|`dissens`) + one empty column per variable + `codierer`.
  - with `--import-datei`: read filled CSV; `get_or_create_coder(type="human", name=…)`; validate each filled value against `Variable.erlaubte_werte_str()`; `insert_coding(coder_type=human, valid=True, raw_response="")`. Stratum stays in the CSV (source of truth for reportable-vs-diagnostic); **no DB schema change**.
- **`analyze --projekt …`** — pv = `db.latest_prompt_version_id()`. Read `pruefliste.csv` if present → `zufall_ids` (reportable set) and `dissens_ids`. Compute and print:
  - LLM-only reportable (`segment_ids=zufall_ids or None`, `coder_types=["llm"]`),
  - LLM-only diagnostic (`zufall∪dissens`),
  - human-vs-LLM reportable (`coder_types=["llm","human"]`) — only if human codings exist.
  Then `export_all(...)`. Print each variable's alpha (+CI). Write a compact `ergebnisse/reliabilitaet.json` summary (HTML report is M3).

`main` maps `KodiakError` → print German message to stderr, `return 1`; success `return 0`.

---

## 2. Dependency waves (parallel build with disjoint file ownership)

Each agent owns `kodiak/<module>.py` **and** `tests/test_<module>.py`. Stub the public signatures in Wave 0 first (a 15-minute "signature freeze" commit) so later waves can import against real symbols.

- **Wave 0 — foundation (fully parallel, no intra-M1 deps):**
  - `config.py` (models, loaders, `KodiakError`, `ProjectPaths`, path resolvers) — *unblocks everyone; do this first / assign strongest agent.*
  - `db.py` (schema + `Database`) — depends only on stdlib + `Segment` type-hint (use `TYPE_CHECKING` import to avoid a hard cycle).
  - `importers/base.py` (`Document`, registry).

- **Wave 1 — parallel, depend on Wave 0:**
  - `importers/generic_csv.py` (needs `base` + `config.resolve_data_path`).
  - `segmenter.py` (pure; needs nothing but defines `Segment`; can start immediately).
  - `prompts.py` (needs `config.Codebuch`).
  - `reliability.py` (needs `numpy`/`krippendorff` + `config.Variable.typ`; accepts plain dicts so it does **not** depend on `db` for its unit tests).

- **Wave 2 — depend on Wave 0+1:**
  - `coding.py` (needs `config`, `db`, `prompts`, `importers`? no — only segment text from db; `MockLLM` needs `Codebuch`).
  - `export.py` (needs `config`, `db`; owns `consensus`).

- **Wave 3 — integration:**
  - `cli.py` (wires all of the above; owns `init/import/segment/code/review/analyze`).
  - `tests/test_integration.py` (end-to-end on `examples/` with `--mock`; may be co-owned by the cli agent).

Interface stability rule: nothing in Waves 1–3 may change a Wave 0 signature without pinging the config/db owner (the freeze is the contract).

---

## 3. Test plan per module (`tests/test_<module>.py`)

Use `pytest` + `tmp_path`. No network. `pandas`, `numpy`, `krippendorff` are available.

### `test_config.py`
- **Valid**: `examples/beispiel_config.yaml` and `examples/beispiel_codebuch.yaml` load without error; `Config.aktive_modelle()` returns the mistral model; codebuch nominal shorthand (`kategorien: [a, b, c]`) parses into 3 `Kategorie` with `wert==label`.
- **Failures (assert `KonfigurationsFehler`, message contains the German cue)**: missing `modelle` (→ "modelle"); typo `strategiee` under segmentierung (extra=forbid → "Unbekanntes Feld"); bad enum `strategie: satzweise` (→ lists allowed values); ordinal variable with a non-int `wert` (→ German "ordinal … ganze Zahl"); `strategie: regex` without `regex` (→ "regex … Trennmuster").
- **Path resolution**: `resolve_project_dir("beispiel")` → `cwd/projekte/beispiel`; existing dir passes through; `resolve_data_path("examples/beispiel_daten.csv", tmp)` resolves from cwd; missing file → error naming both tried locations.

### `test_db.py`
- Schema: after `init_schema`, all §5 tables/columns exist (`PRAGMA table_info`); the codings UNIQUE index exists.
- `insert_document` dedup: same `source_id` twice → 1 row, same id returned.
- `get_or_create_coder`/`get_or_create_prompt_version` idempotent by identity.
- `insert_coding`: first insert True; identical key → False (no dup); different `repeat_index` → new row True.
- `existing_coding_keys` returns the expected `(seg,coder,var,repeat)` tuples.

### `test_segmenter.py`
- `ganzer_text`: 1 segment, `char_start=0`, `char_end=len(text)`, `text==input`.
- `absaetze`: 3 blank-line-separated paragraphs → 3 segments; assert `text[s.char_start:s.char_end]==s.text` for each; `position` 0,1,2.
- merge-short: two paragraphs where the first is `< min_zeichen` with large `min_zeichen` → 1 merged segment spanning both; offsets correct.
- trailing-short leftover merges into previous segment.
- `regex` split with a custom pattern; offsets correct.
- `zusammenhaengend` → `SegmentierungFehler`.

### `test_prompts.py`
- `build_system_prompt(codebuch)` contains each variable name, each category label + `definition` + `abgrenzung`, the anchor `beispiele`, and JSON keys `codierungen`,`variable`,`wert`,`belege`,`begruendung`.
- `response_format() == {"type": "json_object"}`.
- `prompt_version_hash` deterministic (same inputs → same hash), changes when codebook_yaml changes by one character, is a 64-char hex.
- `build_user_prompt` wraps the segment between the two markers exactly once.

### `test_importers.py` (generic_csv + registry)
- `get_importer("generic_csv")` returns an object satisfying `Importer`; `get_importer("nope")` → `ImporterNichtGefunden` whose message lists `generic_csv`.
- Load `examples/beispiel_daten.csv` with the example `spalten` mapping → 20 Documents; `source_id` from `id`; `date=="2024-01-10"` for row 1; `meta=={"quelle":"forum"}`; all `text` non-empty.
- **Date optional**: mapping without `datum` → every `Document.date is None` (AC#8).

### `test_coding.py`
- **Quote normalization** (`quote_in_segment`):
  - whitespace: segment `"Hallo   Welt\nwie   geht's"`, quote `"Hallo Welt wie geht's"` → True.
  - quote chars: segment contains `„Homeoffice"` (typographic), quote `"Homeoffice"` (straight) → True.
  - case: quote `"HOMEOFFICE"` vs segment `"Homeoffice ist gut"` → True (casefold).
  - umlaut/NFC: quote `"Bürofläche"` vs segment `"…Bürofläche…"` → True even if one side is NFD-decomposed.
  - negative: quote `"völliger Unsinn"` not present → False.
  - ellipsis: quote `"Ich spare … produktiver"` where both fragments occur in order → True; wrong order → False.
- `parse_response`: strict JSON parses; JSON embedded in prose (```json … ```) is extracted; garbage → `ResponseParseError`.
- `validate_codierung`: correct answer → all valid; wert not in allowed categories → that variable `valid=False` with German error; hallucinated quote → `valid=False`; missing variable → invalid result for it.
- **MockLLM**: `complete` returns valid JSON for the example codebuch; extracted quote is a literal substring of the input segment; two MockLLMs with different `name` produce at least one differing `wert` over the 20 example segments (guarantees non-trivial alpha).
- `make_provider`: `key_env="MISSING"` not in env → `SchluesselFehlt` naming the variable; `provider="ollama"` needs no key.
- **Resume** (tmp db): seed 2 segments, 2 coders, 2 variables, `k=1`; run `run_coding` fully → 8 coding rows; run again → **0 new rows** (idempotent). Then delete 2 rows, re-run → exactly those 2 refilled, total back to 8, no dup. Simulate crash by pre-inserting a partial subset and asserting only the gap is filled.

### `test_reliability.py`
- **Canonical published nominal reference** (from the `krippendorff` PyPI package docs / Krippendorff): 3 coders × 15 units, missing `*`→`np.nan`:
  - A: `[*, *, *, *, *, 3, 4, 1, 2, 1, 1, 3, 3, *, 3]`
  - B: `[1, *, 2, 1, 3, 3, 4, 3, *, *, *, *, *, *, *]`
  - C: `[*, *, 2, 1, 3, 4, 4, *, 2, 1, 1, 3, 3, *, 4]`
  - Assert `krippendorff_alpha(matrix, "nominal") == pytest.approx(0.6913580246913580, rel=1e-6)` and `"interval" == pytest.approx(0.8108453680823531, rel=1e-6)`.
- **Perfect agreement**: 2 coders, 4 units, all equal → alpha `== 1.0` (nominal and ordinal).
- **build_matrix**: from synthetic coding dicts, nominal string categories map to stable int indices in codebuch order; missing coder cells become `np.nan`; ordinal `value="2"` → `2`. Assert kodiak's `krippendorff_alpha(built_matrix, "ordinal")` equals a direct `krippendorff.alpha(same_matrix, level_of_measurement="ordinal")` (validates the wrapper/encoder, since no canonical ordinal constant exists for the fixture).
- **percent_agreement** hand case: 2 coders, 4 units, 3 agree → `0.75`.
- **Undefined**: single coder → `alpha is None` (no crash).
- **bootstrap_ci** seeded → reproducible `(low, high)` across two calls; `low <= point <= high` roughly.

### `test_export.py`
- `consensus`: nominal `["a","a","b"]`→`("a", True)`; tie `["a","b"]`→`(<one>, False)`; ordinal `["0","1","2"]`→`("1", True)`; even split `["0","3"]`→ non-integer median → `konsens_eindeutig=False`.
- `export_long` on a small tmp db: file exists, UTF-8, header has expected columns incl. `valid`, invalid rows present, umlauts round-trip.
- `export_wide`: one row per segment, `konsens__<var>` columns present with correct value/flag.
- **Date optional**: all documents `date=None` → no `datum` column in either CSV, still succeeds.

### `test_integration.py` (DoD)
- In `tmp_path`: build a project dir; write `config.yaml` with **two** models both `provider: mock` (`mock-a`, `mock-b`), `segmentierung.strategie: ganzer_text`, `import.importer: generic_csv`, `params.datei` = absolute path to `examples/beispiel_daten.csv`, `spalten` as in the example; write `codebuch.yaml` = copy of `examples/beispiel_codebuch.yaml`; `auswertung.zeiteinheit: keine`.
- Drive the pipeline (via `cli.main([...])` or the module functions): `import` → 20 documents; `segment` → 20 segments; `code --mock` → `20 × 2 coders × 2 variables = 80` codings, all `valid=1` (mock always valid); `analyze` → `datensatz.csv` and `datensatz_wide.csv` exist and are non-empty, and `reliability_report` yields a **float alpha per variable** (`haltung` ordinal, `fokus` nominal) in `[-1, 1]`.
- **Idempotent resume**: run `code --mock` again → 0 new coding rows. **Hard-stop resume**: pre-remove a subset of codings, rerun → exactly the gap refilled, total back to 80, no duplicates (AC#3).
- Assert every quote in `datensatz.csv` is a literal (normalized) substring of its segment OR that row is `valid=false` (AC#4) — for the mock, all valid.

---

## 4. Key design decisions (with rationale)

1. **Project dir & `--projekt` semantics.** `resolve_project_dir(v)`: existing dir or contains a path separator → treat as a path; otherwise `cwd/projekte/<v>`. All artifacts (`config.yaml`, `codebuch.yaml`, `projekt.db`, `ergebnisse/`, `daten/…`) live under that root via `ProjectPaths`. `--config/--codebuch/--db/--ergebnisse` overrides exist so the shipped `examples/` project runs into a scratch dir without polluting the tracked `examples/`. Rationale: matches §4 layout, keeps the example runnable and testable.
2. **Config-relative data paths** resolved by `resolve_data_path` trying **cwd then project_dir** (absolute wins outright). Rationale: the example's `examples/beispiel_daten.csv` only resolves from repo-root cwd, while real projects keep data under `daten/eingang` in the project dir; trying both satisfies both without magic in the YAML.
3. **`.env` loading** happens once in `cli.main` (`python-dotenv`, cwd upward + `project_dir/.env`). Keys are read from `os.environ` by name (`ModellConfig.key_env`) in `make_provider`, which raises a **friendly German `SchluesselFehlt` before any API call** (edge case §10: missing `.env` → hint, not crash). `config.py` never reads env.
4. **MockLLM bypasses LiteLLM entirely.** `make_provider` returns `MockLLM` directly for `provider=="mock"`. Rationale: LiteLLM's own `mock_response` returns a fixed string and can't emit a *valid literal quote from this segment*; a codebook-aware mock keeps the full validate/retry/insert path exercised. The segment is recovered from the user prompt via explicit `=== SEGMENT START/ENDE ===` markers, so the provider interface stays uniform (`system,user → content`). Determinism is seeded by `(segment_text, variable_name, model_name)` so two mock coders disagree enough to produce a **non-degenerate alpha**.
5. **JSON extraction:** always request `response_format={"type":"json_object"}` (LiteLLM forwards it; Ollama honors `format=json`), but never rely on it — `parse_response` first tries `json.loads`, then extracts the largest balanced-brace block, then fails → content-retry. Rationale: not every OpenAI-compatible endpoint honors `response_format`.
6. **`repeat_index`/`wiederholungen` × UNIQUE.** `k = wiederholungen`; worklist = `segments × coders × variables × range(k)` minus `existing_coding_keys`. One API call codes all variables for one `(segment,coder,repeat)`; each variable inserted with `INSERT OR IGNORE`. A crash mid-insert leaves some variables missing; the resume worklist refills exactly those. `k>1` gives intra-coder repeats even at temperature 0.
7. **Ordinal vs nominal in one TEXT `value` column.** Store ordinal as `str(int)`, nominal as the category string. `reliability.build_matrix` and `export.consensus` branch on `variable.typ`: ordinal → cast to int and use the int directly; nominal → map to a stable integer index by codebook order (krippendorff requires numeric arrays). Consensus: nominal→mode (tie ⇒ `konsens_eindeutig=False`), ordinal→median (non-integer median ⇒ store `median_low`, flag `False`).
8. **Prompt-version hash over skeleton + raw YAML** (not re-serialized), stored as `template_text` + `codebook_yaml` in `prompt_versions`; reliability/export default to `latest_prompt_version_id()` (§8.4). Old codings survive a codebook change and are simply not the latest pv.
9. **CLI = stdlib argparse** (no typer/click in requirements; do not add deps).
10. **Reportable vs diagnostic** kept out of the schema: `pruefliste.csv` carries a `stratum` column (`zufall`/`dissens`); `analyze` reads it to pass `segment_ids` to `reliability_report`. No DB migration (CLAUDE.md).

---

## 5. Risks / gotchas for reviewers

1. **krippendorff input format.** `reliability_data` must be `(coders × units)` and **numeric**; missing = `np.nan` (float array). Two failure modes to guard: (a) transposed matrix → silently wrong alpha (add an orientation assertion / the canonical 0.6914 test catches it); (b) passing string categories → the library errors → must encode nominal to int indices first.
2. **Alpha undefined states.** `<2` coders, a single unit, or no overlapping units make `krippendorff.alpha` raise or return `nan`. Wrap and return `None`; the example config ships with **one** model — the DoD run needs **≥2 mock coders** (the integration fixture adds `mock-b`), otherwise inter-coder alpha is undefined.
3. **SQLite + ThreadPool.** Default `check_same_thread=True` forbids cross-thread use. Use one shared connection with `check_same_thread=False`, WAL, `busy_timeout=5000`, and a `threading.Lock` around every write (`insert_coding`). Never share a cursor across threads. Commit per insert (§4 robustness). Reads (worklist/export/reliability) stay on the main thread. (Alternative: a single writer-queue thread — noted, but the lock is simpler and inserts are fast vs. LLM latency.)
4. **pandas `to_csv`.** Must pass `index=False` (else a phantom index column), `encoding="utf-8"` (Windows default is cp1252 → mojibake), keep default decimal `.`. Read CSVs with `dtype=str, keep_default_na=False` so `source_id`/text aren't coerced (e.g. `"NA"`, numeric-looking ids) and empty cells stay `""` not `NaN`.
5. **YAML quirks.** `import` is a reserved word → pydantic `Field(alias="import")` + `populate_by_name=True`. `von: 2020-01-01` parses to `datetime.date`, not str — importers/date handling must normalize any date to ISO **string**; never let a `date` object reach the DB or export.
6. **Unicode / German umlauts.** `normalize_quote` must `unicodedata.normalize("NFC", …)` both sides before matching (LLMs may emit NFD). CSV I/O explicitly UTF-8. Note: Excel-on-Windows may misread UTF-8 without BOM; M1 stays UTF-8 (no BOM) — flag for M5 if users complain.
7. **LiteLLM specifics.** Model-string prefixes differ (`openai/…` + `api_base`, `ollama/…`, `anthropic/…`); wrong prefix → provider misrouting. Retryable exception set must be verified against the installed `litellm.exceptions` (RateLimitError/APIConnectionError/Timeout/InternalServerError/ServiceUnavailableError). Ollama-not-running → connection error should surface a German hint (edge case §10) — catch in the provider and re-raise as a `KodiakError` with the start command.
8. **`extra="forbid"` strictness.** Great for typo detection, but every optional block (`relevanzfilter`, `auswertung`, `pruefung`, `codierung`) must have real defaults so the minimal example config validates. Verify `examples/beispiel_config.yaml` passes on day one (it omits several sub-fields).
9. **Prompt-hash stability.** Must hash the **raw** codebook text; re-serializing via yaml/pydantic reorders keys and produces a different hash on every load → spurious new prompt versions and broken resume. Keep `read_codebuch_raw`.
10. **Mock determinism vs test brittleness.** Because mock output depends on a content hash, the integration test must assert alpha *shape/range* (finite float in `[-1,1]`, per variable) — not an exact constant. Exact-value assertions belong only to the reliability unit tests with hand-built matrices (the 0.6914 canonical case).
11. **Consensus edge cases.** Even coder counts → ordinal median can be `x.5` (not a real category) and nominal can tie; both must set `konsens_eindeutig=False` rather than fabricate a label (§8.7 "ohne Mehrheit … geflaggt").
12. **Windows paths.** `pathlib` everywhere; never string-concatenate paths; `ProjectPaths` centralizes layout so no module hardcodes separators.

---

### Critical Files for Implementation
- /Users/noah/Documents/Claude Code access/kodiak/kodiak/config.py
- /Users/noah/Documents/Claude Code access/kodiak/kodiak/db.py
- /Users/noah/Documents/Claude Code access/kodiak/kodiak/coding.py
- /Users/noah/Documents/Claude Code access/kodiak/kodiak/reliability.py
- /Users/noah/Documents/Claude Code access/kodiak/kodiak/cli.py
---

## 6. Post-review amendments (binding, supersede §1 where they conflict)

Adopted after the adversarial verification round (2026-07-02). All are additive or
behavioral fixes; public signatures from §1 otherwise remain frozen.

1. **Provider vs. content failures (`coding.py`)**: a provider/network error that
   survives `call_with_backoff` inserts **no** coding row (the UNIQUE key stays
   missing → resume refills it), pauses further submissions for that model,
   and finishes the run with `status='error'` plus `stats['n_provider_fehler']`
   and a German `stats['fehler']` message (incl. `ollama serve` hint).
   `cmd_code` prints that message to stderr and exits 1. Only content-level
   failures (bad JSON / disallowed wert / non-literal beleg after the one
   content-retry) are persisted as `valid=false`.
2. **Content-retry merges**: attempt-1 results that are valid survive; only
   still-invalid variables take their outcome from attempt 2.
3. **Forced mock identity**: `run_coding(force_mock=True)` registers non-mock
   models as coder `"<name> (mock)"` (provider `mock`), keeping mock and real
   codings separate in worklist, export and alpha.
4. **`parse_response`** tries all balanced `{...}` candidates, largest first.
5. **`normalize_quote`** strips U+00AD/U+200B/U+200C/U+200D/U+FEFF and uses
   `lower()` (not `casefold()`); a beleg without any letter/digit after
   normalization is invalid ("kein zitierfähiger Text").
6. **`Database.get_or_create_coder`** refreshes provider/model/params/active on
   reuse when passed non-None values (`active` default changed to `None`).
7. **`Database.delete_coding(*, segment_id, coder_id, variable,
   prompt_version_id, repeat_index=0) -> bool`** — new method; replace path for
   human corrections (`review --import-datei --ersetzen`).
8. **`_import_pruefliste`** validates the whole file before writing (segment ids
   exist, values allowed; German error, atomic), counts real inserts, reports
   skips, supports `--ersetzen`; runs are never left `status='running'`.
9. **Reportable vs. diagnostic (`cmd_analyze`)**: the human-vs-LLM reportable
   block is computed strictly over `stratum=='zufall'` ids and skipped (with a
   German warning) when none exist; strata values other than exact
   `zufall`/`dissens` abort; block labels and `reliabilitaet.json` carry
   `segment_set` (`zufallsstichprobe`|`gesamter_korpus`|`zufall_und_dissens`)
   and `n_segmente`; the human block requires human codings under the analyzed
   prompt version.
10. **Stratified sampling** uses largest-remainder (Hare) apportionment of the
    global quota `round(N*pct/100)` (min 1 when pct>0), so dated corpora sample
    the same fraction as undated ones.
11. **Prompt-version resolution**: `analyze` (and pruefliste import) resolve the
    prompt version via the hash of the *active* codebook; fallback to
    `latest_prompt_version_id()` only with a German warning.
12. **`reliability_report(..., scope="reportable")`** — additive param so the
    caller sets `ReliabilityReport.scope`. `LLMProvider.complete` declares
    `response_format: dict | None = None` (default added).
13. Test files: registry tests live in `tests/test_importers_base.py`, CSV
    importer tests in `tests/test_generic_csv.py`; `tests/conftest.py` (owned by
    the cli/integration agent) puts the repo root on `sys.path`.
