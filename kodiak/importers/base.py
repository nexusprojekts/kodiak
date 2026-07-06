"""Importer interface and registry.

Defines the shared ``Document`` dataclass produced by every importer, the
``Importer`` protocol (``load(params, *, project_dir) -> Iterator[Document]``),
and a small name-based registry so concrete importers can register themselves
via the ``@register_importer("<name>")`` class decorator. See M1 contract §1.3
and PROJEKTPLAN.md §8.1.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from kodiak.config import KodiakError
from kodiak.i18n import t


class ImportFehler(KodiakError):
    """Raised when an importer cannot read or interpret its input data."""


class ImporterNichtGefunden(KodiakError):
    """Raised when a requested importer name is not in the registry."""


@dataclass
class Document:
    """A single source document produced by an importer.

    ``date`` is an ISO ``YYYY-MM-DD`` string or ``None`` (dates are optional and
    must survive import -> DB -> export unchanged). ``meta`` carries arbitrary
    importer-specific metadata columns.
    """

    source_id: str
    title: str | None
    date: str | None
    text: str
    meta: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Importer(Protocol):
    """Protocol every concrete importer must satisfy."""

    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
        ...


_REGISTRY: dict[str, type] = {}


def register_importer(name: str):
    """Class decorator registering an importer implementation under ``name``."""

    def _decorator(cls: type) -> type:
        _REGISTRY[name] = cls
        return cls

    return _decorator


def get_importer(name: str) -> Importer:
    """Instantiate and return the importer registered under ``name``.

    Raises ``ImporterNichtGefunden`` (localized message listing the available
    importers) if no importer is registered under that name.
    """
    try:
        cls = _REGISTRY[name]
    except KeyError:
        verfuegbar = ", ".join(sorted(_REGISTRY)) or t("error.common.none")
        raise ImporterNichtGefunden(
            t("error.importers.unknown_importer", name=name, verfuegbar=verfuegbar)
        )
    return cls()


def available_importers() -> list[str]:
    """Return the sorted list of registered importer names."""
    return sorted(_REGISTRY)
