"""Pydantic models validating config.yaml and codebuch.yaml, plus path resolution.

This module owns the shared configuration data model (``Config``, ``Codebuch``,
``Variable``, ``Kategorie``, ``ModellConfig``), the base exception hierarchy
(``KodiakError`` / ``KonfigurationsFehler``), the loaders that turn YAML files
into validated models with friendly German error messages, and the project
path layout (``ProjectPaths`` + resolvers). It never touches the environment;
``.env`` loading happens in ``cli.py``.

See docs/PROJEKTPLAN.md §6 and docs/dev/M1_CONTRACT.md §1.1 for the contract.
All identifiers/docstrings are English; user-facing strings are German.
"""

from __future__ import annotations

import os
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


# --------------------------------------------------------------------------- #
# Exceptions
# --------------------------------------------------------------------------- #
class KodiakError(Exception):
    """Base class for all kodiak errors. ``str()`` carries a German message."""


class KonfigurationsFehler(KodiakError):
    """Raised for invalid or unreadable configuration files (German message)."""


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
            raise ValueError(
                "segmentierung.strategie == 'regex' erfordert ein Trennmuster "
                "im Feld 'regex'."
            )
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
    max_parallel: int = 4
    max_tokens: int | None = None
    preis_prompt_eur_pro_1k: float | None = None
    preis_completion_eur_pro_1k: float | None = None
    aktiv: bool = True

    @model_validator(mode="after")
    def _modell_id_required(self) -> "ModellConfig":
        if self.provider != "mock" and not self.modell_id:
            raise ValueError(
                f"Modell '{self.name}': Feld 'modell_id' ist erforderlich "
                f"(außer bei provider 'mock')."
            )
        return self


class CodierungConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wiederholungen: int = 1
    dokument_kontext: bool = False
    kostenlimit_eur: float | None = None

    @model_validator(mode="after")
    def _wiederholungen_min(self) -> "CodierungConfig":
        if self.wiederholungen < 1:
            raise ValueError("codierung.wiederholungen muss mindestens 1 sein.")
        return self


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
                        f"Variable '{self.name}': ordinal-Variable erfordert eine "
                        f"ganze Zahl als 'wert' (Kategorie '{k.label}' hat "
                        f"'{k.wert}')."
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

    def variable(self, name: str) -> Variable:
        """Look up a variable by name; raise ``KonfigurationsFehler`` if unknown."""
        for v in self.variablen:
            if v.name == name:
                return v
        bekannt = ", ".join(self.variablen_namen()) or "(keine)"
        raise KonfigurationsFehler(
            f"Unbekannte Variable '{name}'. Bekannte Variablen: {bekannt}."
        )

    def variablen_namen(self) -> list[str]:
        return [v.name for v in self.variablen]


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
    """Translate a pydantic ``ValidationError`` into German sentences."""
    sentences: list[str] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        etype = err.get("type", "")
        path = _loc_path(loc)
        if etype == "missing":
            field = "import" if (loc and loc[-1] == "import_") else (loc[-1] if loc else path)
            sentences.append(f"Pflichtfeld '{field}' fehlt.")
        elif etype == "extra_forbidden":
            field = loc[-1] if loc else "?"
            parent = _loc_path(loc[:-1]) or "der Konfiguration"
            sentences.append(f"Unbekanntes Feld '{field}' in {parent}.")
        elif etype == "literal_error":
            ctx = err.get("ctx") or {}
            expected = ctx.get("expected")
            if expected:
                sentences.append(
                    f"Ungültiger Wert für {path} – erlaubt: {_clean_expected(str(expected))}."
                )
            else:
                sentences.append(f"Ungültiger Wert für {path}.")
        elif etype == "value_error":
            msg = err.get("msg", "")
            # pydantic prefixes custom ValueError messages with "Value error, ".
            if msg.startswith("Value error, "):
                msg = msg[len("Value error, ") :]
            if msg and not msg.endswith((".", "!", "?")):
                msg += "."
            sentences.append(msg or f"Ungültiger Wert für {path}.")
        else:
            msg = err.get("msg", "Ungültiger Wert")
            where = f" ({path})" if path else ""
            sentences.append(f"{msg}{where}.")
    return f"Fehler in {dateiname}: " + " ".join(sentences)


# --------------------------------------------------------------------------- #
# Loaders
# --------------------------------------------------------------------------- #
def _read_text(path: Path) -> str:
    path = Path(path)
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise KonfigurationsFehler(f"Datei nicht gefunden: {path}.") from exc
    except OSError as exc:
        raise KonfigurationsFehler(f"Datei '{path}' konnte nicht gelesen werden: {exc}.") from exc


def _load_yaml(path: Path) -> Any:
    text = _read_text(path)
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise KonfigurationsFehler(
            f"Datei '{Path(path).name}' enthält kein gültiges YAML: {exc}."
        ) from exc


def load_config(path: Path) -> Config:
    """Load and validate config.yaml, raising ``KonfigurationsFehler`` in German."""
    data = _load_yaml(path) or {}
    if not isinstance(data, dict):
        raise KonfigurationsFehler(
            f"Fehler in {Path(path).name}: Datei muss ein YAML-Mapping enthalten."
        )
    try:
        return Config.model_validate(data)
    except ValidationError as exc:
        raise KonfigurationsFehler(_format_pydantic_errors(exc, Path(path).name)) from exc


def load_codebuch(path: Path) -> Codebuch:
    """Load and validate codebuch.yaml, raising ``KonfigurationsFehler`` in German."""
    data = _load_yaml(path) or {}
    if not isinstance(data, dict):
        raise KonfigurationsFehler(
            f"Fehler in {Path(path).name}: Datei muss ein YAML-Mapping enthalten."
        )
    try:
        return Codebuch.model_validate(data)
    except ValidationError as exc:
        raise KonfigurationsFehler(_format_pydantic_errors(exc, Path(path).name)) from exc


def read_codebuch_raw(path: Path) -> str:
    """Return the codebook file text verbatim (used for the prompt-version hash)."""
    return _read_text(path)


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
        f"Datendatei '{raw}' nicht gefunden. Gesucht in: "
        f"{candidates[0]} und {candidates[1]}."
    )
