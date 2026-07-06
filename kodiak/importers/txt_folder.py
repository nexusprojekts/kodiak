"""TXT folder importer: one plain-text file = one document.

Reads every file matching a glob pattern in a folder (optionally recursively) and
turns each into a :class:`Document`. Text is decoded with the configurable
``encoding`` param (default ``utf-8``; a leading UTF-8 BOM — common in files
saved by Windows editors — is stripped); a decode failure raises
:class:`ImportFehler` (``error.folder_import.lesefehler``). All other behaviour
(folder resolution, date extraction from the filename stem, optional metadata
CSV, deterministic sort order) is shared via :mod:`kodiak.importers.folder_utils`.

See docs/PROJEKTPLAN.md §8.1 and docs/dev/M5_CONTRACT.md §1.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from kodiak.i18n import t
from kodiak.importers.base import Document, ImportFehler, register_importer
from kodiak.importers.folder_utils import iter_folder_documents


@register_importer("txt_folder")
class TxtFolderImporter:
    """Importer turning each plain-text file in a folder into a Document."""

    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
        """Yield one :class:`Document` per matching ``.txt`` file.

        Raises :class:`ImportFehler` on a missing folder, no matching files, an
        invalid ``datum_regex``, a metadata-CSV problem, or a file that cannot be
        decoded with the requested ``encoding``.
        """
        if not isinstance(params, dict):
            params = {}
        encoding = params.get("encoding") or "utf-8"

        def _read(path: Path, source_id: str) -> str:
            try:
                # A leading BOM (U+FEFF, typical for Windows-editor UTF-8 files)
                # is markup, not document text — keep it out of segments/exports.
                return path.read_bytes().decode(encoding).removeprefix("\ufeff")
            except (UnicodeDecodeError, LookupError, OSError) as exc:
                raise ImportFehler(
                    t("error.folder_import.lesefehler", datei=source_id, grund=exc)
                ) from exc

        return iter_folder_documents(
            params,
            project_dir=project_dir,
            default_muster="*.txt",
            read_text=_read,
        )
