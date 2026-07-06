"""Pydantic models validating config.yaml and codebuch.yaml, plus path resolution.

This module owns the shared configuration data model (``Config``, ``Codebuch``,
``Variable``, ``Kategorie``, ``ModellConfig``), the base exception hierarchy
(``KodiakError`` / ``KonfigurationsFehler``), the loaders that turn YAML files
(or raw YAML text) into validated models with friendly localized error
messages, the YAML dumpers/savers used by the UI, and the project path layout
(``ProjectPaths`` + resolvers). It never touches the environment; ``.env``
loading happens in ``cli.py``.

See docs/PROJEKTPLAN.md §6 and docs/dev/M2_CONTRACT.md §2 for the contract.
All identifiers/docstrings are English; user-facing strings go through
``kodiak.i18n.t`` (English default, German fully maintained).
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from kodiak.i18n import t


# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #
class KodiakError(Exception):
    """Base class for all kodiak errors. ``str()`` carries a localized message."""


class KonfigurationsFehler(KodiakError):
    """Raised for invalid or unreadable configuration files (localized message)."""


# Reserved coding variable holding human relevance judgments (values "1"/"0").
# It is excluded from alpha and exports and surfaces only in the reliability
# report / methods report (plan §8.3). User codebooks may not use this name.
RELEVANZ_VARIABLE = "_relevanz"


# --------------------------------------------------------------------------- #
# config.yaml models
# --------------------------------------------------------------------------- #
class ProjektConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    beschreibung: str | None = None


class ImportConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    importer: str
    params: dict[str, Any] = Field(default_factory=dict)


class SegmentierungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategie: Literal["ganzer_text", "absaetze", "regex", "zusammenhaengend"] = "ganzer_text"
    min_zeichen: int = 200
    regex: str | None = None  # trennmuster, required iff strategie == "regex"

    @model_validator(mode="after")
    def _regex_required(self) -> "SegmentierungConfig":
        if self.strategie == "regex" and not self.regex:
            raise ValueError(t("error.config.regex_missing"))
        return self


class RelevanzfilterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    aktiv: bool = False
    methode: Literal["schlagwoerter", "llm", "beides"] | None = None
    schlagwoerter: list[str] = Field(default_factory=list)
    modell: str | None = None


class ModellConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    provider: Literal["openai_compatible", "ollama", "anthropic", "mock"]
    modell_id: str | None = None
    base_url: str | None = None
    key_env: str | None = None
    temperature: float = 0.0
    seed: int | None = 42  # None disables; passed to providers via drop_params (plan §8.4)
    max_parallel: int = 4
    max_tokens: int | None = None
    preis_prompt_eur_pro_1k: float | None = None
    preis_completion_eur_pro_1k: float | None = None
    aktiv: bool = True

    @model_validator(mode="after")
    def _modell_id_required(self) -> "ModellConfig":
        if self.provider != "mock" and not self.modell_id:
            raise ValueError(t("error.config.modell_id_required", name=self.name))
        return self


class CodierungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wiederholungen: int = 1
    dokument_kontext: bool = False
    kostenlimit_eur: float | None = None

    @model_validator(mode="after")
    def _wiederholungen_min(self) -> "CodierungConfig":
        if self.wiederholungen < 1:
            raise ValueError(t("error.config.wiederholungen_min"))
        return self


class PruefungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stichprobe_prozent: float = 0.0
    stichprobe_min_n: int = 0  # 0 = inactive; sample size = max(percentage draw, this)
    dissens_faelle_einschliessen: bool = False
    blind: bool = True
    # M4: validation sample over the segments the relevance filter discarded
    # (plan §8.3); size = max(percentage draw, absolute minimum).
    gefiltert_prozent: float = 5.0  # % of discarded segments sampled
    gefiltert_min_n: int = 30  # minimum discarded-sample size

    @model_validator(mode="after")
    def _stichprobe_prozent_range(self) -> "PruefungConfig":
        if not (0 <= self.stichprobe_prozent <= 100):
            raise ValueError(t("error.config.stichprobe_prozent"))
        return self

    @model_validator(mode="after")
    def _stichprobe_min_n_min(self) -> "PruefungConfig":
        if self.stichprobe_min_n < 0:
            raise ValueError(t("error.config.stichprobe_min_n"))
        return self

    @model_validator(mode="after")
    def _gefiltert_prozent_range(self) -> "PruefungConfig":
        if not (0 <= self.gefiltert_prozent <= 100):
            raise ValueError(t("error.config.gefiltert_prozent"))
        return self

    @model_validator(mode="after")
    def _gefiltert_min_n_min(self) -> "PruefungConfig":
        if self.gefiltert_min_n < 0:
            raise ValueError(t("error.config.gefiltert_min_n"))
        return self


class ExterneReiheConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    datei: str
    name: str


class AuswertungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zeiteinheit: Literal["keine", "woche", "monat", "quartal", "jahr"] = "keine"
    datumsfeld: str | None = None
    externe_reihen: list[ExterneReiheConfig] = Field(default_factory=list)


class StabilitaetConfig(BaseModel):
    # Prompt-stability module (plan §8.9): number of paraphrases of the system
    # prompt scaffold and the size of the random subsample coded with each
    # variant. Diagnostic only — never a validity/reliability claim.
    model_config = ConfigDict(extra="forbid")
    paraphrasen: int = Field(default=5, ge=1)
    subsample_n: int = Field(default=30, ge=2)


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    sprache: Literal["en", "de"] = "en"
    projekt: ProjektConfig
    # import_/modelle are optional so partially-complete, wizard-resumable configs
    # load; the consumers (workflow.py) guard against None/empty (M2_CONTRACT §2.2).
    import_: ImportConfig | None = Field(default=None, alias="import")
    segmentierung: SegmentierungConfig = Field(default_factory=SegmentierungConfig)
    relevanzfilter: RelevanzfilterConfig = Field(default_factory=RelevanzfilterConfig)
    modelle: list[ModellConfig] = Field(default_factory=list)
    codierung: CodierungConfig = Field(default_factory=CodierungConfig)
    pruefung: PruefungConfig = Field(default_factory=PruefungConfig)
    auswertung: AuswertungConfig = Field(default_factory=AuswertungConfig)
    stabilitaet: StabilitaetConfig = Field(default_factory=StabilitaetConfig)

    def aktive_modelle(self) -> list[ModellConfig]:
        """Return the models flagged ``aktiv`` (i.e. actually used for coding)."""
        return [m for m in self.modelle if m.aktiv]


# --------------------------------------------------------------------------- #
# codebuch.yaml models
# --------------------------------------------------------------------------- #
class Beispiele(BaseModel):
    model_config = ConfigDict(extra="forbid")
    positiv: list[str] = Field(default_factory=list)
    negativ: list[str] = Field(default_factory=list)


class Kategorie(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wert: int | str  # ordinal -> int, nominal -> str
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

    @field_validator("name")
    @classmethod
    def _name_not_reserved(cls, v: str) -> str:
        # Names starting with "_" are reserved for internal coding variables
        # (e.g. RELEVANZ_VARIABLE); reject them in user codebooks (plan §8.3).
        if isinstance(v, str) and v.startswith("_"):
            raise ValueError(t("error.config.variable_name_reserved", name=v))
        return v

    @field_validator("kategorien", mode="before")
    @classmethod
    def _normalize_kategorien(cls, v: Any) -> Any:
        """Accept the shorthand ``kategorien: [migration_asyl, ...]`` (plan §6.2).

        A bare string item becomes ``Kategorie(wert=<str>, label=<str>)``.
        """
        if isinstance(v, list):
            out = []
            for item in v:
                if isinstance(item, str):
                    out.append({"wert": item, "label": item})
                else:
                    out.append(item)
            return out
        return v

    @model_validator(mode="after")
    def _typ_consistency(self) -> "Variable":
        if self.typ == "ordinal":
            for k in self.kategorien:
                # bool is a subclass of int; reject it explicitly.
                if not isinstance(k.wert, int) or isinstance(k.wert, bool):
                    raise ValueError(
                        t(
                            "error.config.ordinal_int",
                            name=self.name,
                            label=k.label,
                            wert=k.wert,
                        )
                    )
        else:  # nominal -> coerce every value to its string form
            for k in self.kategorien:
                k.wert = str(k.wert)
        return self

    def erlaubte_werte(self) -> list[int | str]:
        """Allowed category values in their native type (int for ordinal)."""
        return [k.wert for k in self.kategorien]

    def erlaubte_werte_str(self) -> list[str]:
        """Allowed category values as strings (for validation / DB comparison)."""
        return [str(k.wert) for k in self.kategorien]


class Codebuch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kontext: str = ""
    variablen: list[Variable]

    @model_validator(mode="after")
    def _has_variablen(self) -> "Codebuch":
        # An empty variable list would make the whole pipeline a silent no-op
        # (code/analyze exit 0 with empty outputs). Reject it like a missing key.
        if not self.variablen:
            raise ValueError(t("error.config.no_variables"))
        return self

    def variable(self, name: str) -> Variable:
        """Look up a variable by name; raise ``KonfigurationsFehler`` if unknown."""
        for v in self.variablen:
            if v.name == name:
                return v
        bekannt = ", ".join(self.variablen_namen()) or t("error.common.none")
        raise KonfigurationsFehler(
            t("error.config.unknown_variable", name=name, bekannt=bekannt)
        )

    def variablen_namen(self) -> list[str]:
        return [v.name for v in self.variablen]


def permute_codebuch(codebuch: Codebuch, *, seed: int) -> Codebuch:
    """Return a deep copy of ``codebuch`` with nominal categories shuffled.

    Used by the pilot category-order test (plan §8.5): coding the same sample
    once with the original order and once with a permuted order diagnoses
    position bias (does a model favor whichever category comes first?).

    Every variable with ``typ == "nominal"`` and at least two categories gets
    its ``kategorien`` shuffled deterministically with
    ``random.Random(f"{seed}:{variable.name}")``. If the shuffled order happens
    to equal the original, it is rotated left by one so the permutation always
    differs. Ordinal variables are left untouched — for them the category order
    is meaningful and must stay fixed. The input ``codebuch`` is never modified;
    the caller serializes the result via :func:`dump_codebuch_yaml`.
    """
    permuted = codebuch.model_copy(deep=True)
    for variable in permuted.variablen:
        if variable.typ != "nominal" or len(variable.kategorien) < 2:
            continue
        original = list(variable.kategorien)
        shuffled = list(original)
        random.Random(f"{seed}:{variable.name}").shuffle(shuffled)
        if shuffled == original:
            shuffled = shuffled[1:] + shuffled[:1]  # rotate left -> guaranteed change
        variable.kategorien = shuffled
    return permuted


# --------------------------------------------------------------------------- #
# Error formatting
# --------------------------------------------------------------------------- #
def _loc_path(loc: tuple[Any, ...]) -> str:
    """Join a pydantic error location into a dotted path (``import`` un-aliased)."""
    parts = []
    for x in loc:
        # pydantic uses the field name 'import_' internally; show the YAML key.
        parts.append("import" if x == "import_" else str(x))
    return ".".join(parts)


def _clean_expected(expected: str) -> str:
    """Turn pydantic's ``'a', 'b' or 'c'`` enum hint into ``a, b, c``."""
    return expected.replace(" or ", ", ").replace("'", "")


def _format_pydantic_errors(exc: ValidationError, dateiname: str) -> str:
    """Translate a pydantic ``ValidationError`` into localized sentences."""
    sentences: list[str] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        etype = err.get("type", "")
        path = _loc_path(loc)
        if etype == "missing":
            field = "import" if (loc and loc[-1] == "import_") else (loc[-1] if loc else path)
            sentences.append(t("error.config.required_field_missing", field=field))
        elif etype == "extra_forbidden":
            field = loc[-1] if loc else "?"
            parent = _loc_path(loc[:-1]) or t("error.config.the_configuration")
            sentences.append(t("error.config.unknown_field", field=field, parent=parent))
        elif etype == "literal_error":
            ctx = err.get("ctx") or {}
            expected = ctx.get("expected")
            if expected:
                sentences.append(
                    t(
                        "error.config.invalid_value_allowed",
                        path=path,
                        expected=_clean_expected(str(expected)),
                    )
                )
            else:
                sentences.append(t("error.config.invalid_value", path=path))
        elif etype == "value_error":
            msg = err.get("msg", "")
            # pydantic prefixes custom ValueError messages with "Value error, ".
            # Our validators already raise localized text, so it passes through.
            if msg.startswith("Value error, "):
                msg = msg[len("Value error, ") :]
            if msg and not msg.endswith((".", "!", "?")):
                msg += "."
            sentences.append(msg or t("error.config.invalid_value", path=path))
        else:
            # Fallback: pydantic's own (English) message passes through unchanged.
            msg = err.get("msg", t("error.config.invalid_value_short"))
            where = f" ({path})" if path else ""
            sentences.append(f"{msg}{where}.")
    return t("error.config.error_in_file", dateiname=dateiname) + " ".join(sentences)


# --------------------------------------------------------------------------- #
# Loaders
# --------------------------------------------------------------------------- #
def _read_text(path: Path) -> str:
    path = Path(path)
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise KonfigurationsFehler(t("error.config.file_not_found", path=path)) from exc
    except OSError as exc:
        raise KonfigurationsFehler(
            t("error.config.file_unreadable", path=path, exc=exc)
        ) from exc


def _parse_yaml_text(text: str, dateiname: str) -> Any:
    """Parse YAML *text*, raising a localized ``KonfigurationsFehler`` on error."""
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise KonfigurationsFehler(
            t("error.config.invalid_yaml", name=dateiname, exc=exc)
        ) from exc


def config_from_yaml(text: str, *, dateiname: str = "config.yaml") -> Config:
    """Validate config YAML *text*, raising a localized ``KonfigurationsFehler``.

    Used both by ``load_config`` (after reading the file) and directly by the UI
    to validate pasted YAML. ``dateiname`` names the source in error messages.
    """
    data = _parse_yaml_text(text, dateiname) or {}
    if not isinstance(data, dict):
        raise KonfigurationsFehler(t("error.config.not_a_mapping", name=dateiname))
    try:
        return Config.model_validate(data)
    except ValidationError as exc:
        raise KonfigurationsFehler(_format_pydantic_errors(exc, dateiname)) from exc


def codebuch_from_yaml(text: str, *, dateiname: str = "codebuch.yaml") -> Codebuch:
    """Validate codebook YAML *text*, raising a localized ``KonfigurationsFehler``."""
    data = _parse_yaml_text(text, dateiname) or {}
    if not isinstance(data, dict):
        raise KonfigurationsFehler(t("error.config.not_a_mapping", name=dateiname))
    try:
        return Codebuch.model_validate(data)
    except ValidationError as exc:
        raise KonfigurationsFehler(_format_pydantic_errors(exc, dateiname)) from exc


def load_config(path: Path) -> Config:
    """Load and validate config.yaml (localized ``KonfigurationsFehler``)."""
    return config_from_yaml(_read_text(path), dateiname=Path(path).name)


def load_codebuch(path: Path) -> Codebuch:
    """Load and validate codebuch.yaml (localized ``KonfigurationsFehler``)."""
    return codebuch_from_yaml(_read_text(path), dateiname=Path(path).name)


def read_codebuch_raw(path: Path) -> str:
    """Return the codebook file text verbatim (used for the prompt-version hash)."""
    return _read_text(path)


# --------------------------------------------------------------------------- #
# Dumpers / savers (used by the UI to persist edited configs)
# --------------------------------------------------------------------------- #
def dump_config_yaml(config: Config) -> str:
    """Serialize a ``Config`` to YAML text (round-trips through ``config_from_yaml``).

    Uses the YAML aliases (``import``) and keeps field order. ``None`` values are
    omitted so re-loading yields an equal model — with one exception: a model's
    ``seed`` is load-bearing when ``None`` (``None`` disables the fixed seed,
    which differs from the default 42; plan §8.4). An explicit ``seed: null`` is
    therefore re-injected after the dump so ``code`` omits the seed instead of
    silently reverting to 42 on the next reload.
    """
    data = config.model_dump(mode="json", by_alias=True, exclude_none=True)
    modelle = data.get("modelle")
    if isinstance(modelle, list):
        for m_data, m in zip(modelle, config.modelle):
            if m.seed is None:
                m_data["seed"] = None
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def dump_codebuch_yaml(codebuch: Codebuch) -> str:
    """Serialize a ``Codebuch`` to YAML text (round-trips through ``codebuch_from_yaml``)."""
    data = codebuch.model_dump(mode="json", by_alias=True, exclude_none=True)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def save_config(config: Config, path: Path) -> None:
    """Write ``config`` as UTF-8 YAML to ``path``."""
    Path(path).write_text(dump_config_yaml(config), encoding="utf-8")


def save_codebuch(codebuch: Codebuch, path: Path) -> None:
    """Write ``codebuch`` as UTF-8 YAML to ``path``."""
    Path(path).write_text(dump_codebuch_yaml(codebuch), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Path resolution
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ProjectPaths:
    root: Path
    config_yaml: Path
    codebuch_yaml: Path
    db: Path
    eingang: Path
    extern: Path
    ergebnisse: Path
    log: Path


def resolve_project_dir(name_or_path: str, *, cwd: Path | None = None) -> Path:
    """Resolve the ``--projekt`` argument to a project root directory.

    An existing directory or a value containing a path separator is treated as a
    path; a bare name resolves to ``<cwd>/projekte/<name>``.
    """
    p = Path(name_or_path)
    if p.is_dir():
        return p
    if any(sep and sep in name_or_path for sep in ("/", os.sep)):
        return p
    base = cwd or Path.cwd()
    return base / "projekte" / name_or_path


def project_paths(root: Path) -> ProjectPaths:
    """Build the canonical file layout under ``root`` (see plan §4)."""
    root = Path(root)
    return ProjectPaths(
        root=root,
        config_yaml=root / "config.yaml",
        codebuch_yaml=root / "codebuch.yaml",
        db=root / "projekt.db",
        eingang=root / "daten" / "eingang",
        extern=root / "daten" / "extern",
        ergebnisse=root / "ergebnisse",
        log=root / "ergebnisse" / "log",
    )


def resolve_data_path(raw: str, project_dir: Path, *, cwd: Path | None = None) -> Path:
    """Resolve a config-relative data path.

    Absolute paths are returned as-is. Otherwise ``<cwd>/<raw>`` is tried first
    (so the shipped example config resolves from the repo root), then
    ``<project_dir>/<raw>``; the first existing candidate wins. If neither
    exists a ``KonfigurationsFehler`` naming both locations is raised.
    """
    p = Path(raw)
    if p.is_absolute():
        return p
    base = cwd or Path.cwd()
    candidates = [base / raw, Path(project_dir) / raw]
    for c in candidates:
        if c.exists():
            return c
    raise KonfigurationsFehler(
        t(
            "error.config.data_file_not_found",
            raw=raw,
            cand0=candidates[0],
            cand1=candidates[1],
        )
    )


def init_project(name_or_path: str, *, cwd: Path | None = None) -> ProjectPaths:
    """Resolve a project directory and create the full folder tree.

    Creates ``root``, ``daten/eingang``, ``daten/extern``, ``ergebnisse`` and
    ``ergebnisse/log`` (with parents). Writes no files. Idempotent on bare/empty
    directories. Raises ``KonfigurationsFehler`` when a project already exists
    (a ``config.yaml`` is present in the target).
    """
    root = resolve_project_dir(name_or_path, cwd=cwd)
    paths = project_paths(root)
    if paths.config_yaml.exists():
        raise KonfigurationsFehler(t("error.project.exists", path=root))
    for directory in (paths.root, paths.eingang, paths.extern, paths.ergebnisse, paths.log):
        directory.mkdir(parents=True, exist_ok=True)
    return paths
