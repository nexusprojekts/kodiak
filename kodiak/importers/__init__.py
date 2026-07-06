"""Importer registry package.

Re-exports the registry primitives from :mod:`kodiak.importers.base` and imports
the concrete importer modules so their ``@register_importer`` decorators run at
package import time. Only the M1 importer (``generic_csv``) is imported here;
``txt_folder`` / ``docx_folder`` / ``bundestag_opendata`` are M4/M5.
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

__all__ = [
    "Document",
    "Importer",
    "ImportFehler",
    "ImporterNichtGefunden",
    "available_importers",
    "get_importer",
    "register_importer",
]
