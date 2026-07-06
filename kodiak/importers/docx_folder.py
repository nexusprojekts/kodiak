"""DOCX folder importer: one Word document = one :class:`Document`.

Reads every ``.docx`` file matching a glob pattern in a folder (optionally
recursively) via ``python-docx``. The document text is the concatenation of its
non-empty paragraph texts joined with ``"\\n\\n"``. Tables are ignored in v1
(their cell text is not extracted). An unreadable or corrupt file raises
:class:`ImportFehler` (``error.folder_import.lesefehler``). Folder resolution,
date extraction from the filename stem, optional metadata CSV and deterministic
sort order are shared via :mod:`kodiak.importers.folder_utils`.

See docs/PROJEKTPLAN.md §8.1 and docs/dev/M5_CONTRACT.md §1.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import docx

from kodiak.i18n import t
from kodiak.importers.base import Document, ImportFehler, register_importer
from kodiak.importers.folder_utils import iter_folder_documents


@register_importer("docx_folder")
class DocxFolderImporter:
    """Importer turning each ``.docx`` file in a folder into a Document."""

    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
        """Yield one :class:`Document` per matching ``.docx`` file.

        Raises :class:`ImportFehler` on a missing folder, no matching files, an
        invalid ``datum_regex``, a metadata-CSV problem, or a file that cannot be
        opened/parsed as a Word document.
        """
        def _read(path: Path, source_id: str) -> str:
            try:
                document = docx.Document(str(path))
                paragraphs = [
                    p.text for p in document.paragraphs if p.text and p.text.strip()
                ]
            except Exception as exc:  # noqa: BLE001 — any python-docx failure = unreadable file
                raise ImportFehler(
                    t("error.folder_import.lesefehler", datei=source_id, grund=exc)
                ) from exc
            return "\n\n".join(paragraphs)

        return iter_folder_documents(
            params,
            project_dir=project_dir,
            default_muster="*.docx",
            read_text=_read,
        )
