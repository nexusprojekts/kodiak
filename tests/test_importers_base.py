"""Tests for kodiak.importers.base: Document, registry, get_importer errors."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from kodiak.config import KodiakError
from kodiak.i18n import t
from kodiak.importers import base
from kodiak.importers.base import (
    Document,
    Importer,
    ImportFehler,
    ImporterNichtGefunden,
    available_importers,
    get_importer,
    register_importer,
)


@pytest.fixture
def clean_registry():
    """Snapshot and restore the global importer registry around a test."""
    snapshot = dict(base._REGISTRY)
    try:
        yield base._REGISTRY
    finally:
        base._REGISTRY.clear()
        base._REGISTRY.update(snapshot)


# --------------------------------------------------------------------------- #
# Document                                                                     #
# --------------------------------------------------------------------------- #

def test_document_fields_and_meta_default():
    doc = Document(source_id="42", title="Titel", date="2024-01-10", text="Hallo")
    assert doc.source_id == "42"
    assert doc.title == "Titel"
    assert doc.date == "2024-01-10"
    assert doc.text == "Hallo"
    assert doc.meta == {}


def test_document_meta_defaults_are_independent():
    a = Document(source_id="1", title=None, date=None, text="x")
    b = Document(source_id="2", title=None, date=None, text="y")
    a.meta["k"] = "v"
    assert b.meta == {}


def test_document_accepts_none_date_and_title():
    doc = Document(source_id="1", title=None, date=None, text="text", meta={"quelle": "forum"})
    assert doc.title is None
    assert doc.date is None
    assert doc.meta == {"quelle": "forum"}


# --------------------------------------------------------------------------- #
# Exceptions                                                                   #
# --------------------------------------------------------------------------- #

def test_exceptions_subclass_kodiak_error():
    assert issubclass(ImportFehler, KodiakError)
    assert issubclass(ImporterNichtGefunden, KodiakError)


# --------------------------------------------------------------------------- #
# Registry                                                                     #
# --------------------------------------------------------------------------- #

def test_register_and_get_importer(clean_registry):
    @register_importer("dummy_importer")
    class DummyImporter:
        def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
            yield Document(source_id="1", title=None, date=None, text="hello")

    inst = get_importer("dummy_importer")
    assert isinstance(inst, DummyImporter)
    # Satisfies the runtime-checkable Importer protocol.
    assert isinstance(inst, Importer)
    docs = list(inst.load({}, project_dir=Path(".")))
    assert docs == [Document(source_id="1", title=None, date=None, text="hello")]


def test_register_importer_returns_class(clean_registry):
    @register_importer("returns_cls")
    class SomeImporter:
        def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
            yield from ()

    # Decorator must return the class unchanged so the name stays usable.
    assert SomeImporter.__name__ == "SomeImporter"
    assert get_importer("returns_cls").__class__ is SomeImporter


def test_available_importers_sorted_and_contains_registered(clean_registry):
    @register_importer("zeta")
    class Zeta:
        def load(self, params, *, project_dir):
            yield from ()

    @register_importer("alpha")
    class Alpha:
        def load(self, params, *, project_dir):
            yield from ()

    names = available_importers()
    assert "zeta" in names
    assert "alpha" in names
    assert names == sorted(names)


def test_get_importer_unknown_raises_and_lists_available(clean_registry):
    @register_importer("known_one")
    class Known:
        def load(self, params, *, project_dir):
            yield from ()

    with pytest.raises(ImporterNichtGefunden) as excinfo:
        get_importer("does_not_exist")
    msg = str(excinfo.value)
    # Message is rendered from the i18n catalog (EN by default in tests).
    assert msg == t(
        "error.importers.unknown_importer",
        name="does_not_exist",
        verfuegbar=", ".join(available_importers()),
    )
    assert "does_not_exist" in msg
    assert "known_one" in msg


def test_get_importer_unknown_empty_registry(clean_registry):
    base._REGISTRY.clear()
    with pytest.raises(ImporterNichtGefunden) as excinfo:
        get_importer("anything")
    msg = str(excinfo.value)
    assert "anything" in msg
    # Empty registry falls back to the localized "(none)" fragment.
    assert t("error.common.none") in msg


def test_package_reexports_generic_csv_registration():
    # Importing the package must not fail and must expose the registry API.
    import kodiak.importers as importers_pkg

    assert hasattr(importers_pkg, "get_importer")
    assert hasattr(importers_pkg, "Document")
    # generic_csv module imports cleanly (registration is that agent's concern).
    assert "generic_csv" in dir(importers_pkg)
