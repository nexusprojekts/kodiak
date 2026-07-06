"""Importer registry package.

Re-exports the registry primitives from :mod:`kodiak.importers.base` and imports
the concrete importer modules so their ``@register_importer`` decorators run at
package import time: ``generic_csv`` (M1), ``bundestag_opendata`` (M4) and the
folder importers ``txt_folder`` / ``docx_folder`` (M5).
"""

from kodiak.importers.base import (
    Document,
    Importer,
    ImportFehler,
    ImporterNichtGefunden,
    available_importers,
    get_importer,
    register_importer,
)
from kodiak.importers import generic_csv  # noqa: F401  (registers "generic_csv")
from kodiak.importers import bundestag_opendata  # noqa: F401  (registers "bundestag_opendata")
from kodiak.importers import txt_folder  # noqa: F401  (registers "txt_folder")
from kodiak.importers import docx_folder  # noqa: F401  (registers "docx_folder")

__all__ = [
    "Document",
    "Importer",
    "ImportFehler",
    "ImporterNichtGefunden",
    "available_importers",
    "get_importer",
    "register_importer",
]
