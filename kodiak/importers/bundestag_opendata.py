"""Bundestag open-data importer: one speech (``<rede>``) = one document.

Reads the structured plenary-protocol XML the Deutscher Bundestag publishes under
its Open Data portal (machine-readable ``dbtplenarprotokoll`` DTD, available from
the 19th electoral period onwards). Each ``<rede>`` becomes a :class:`Document`;
the speaker's own paragraphs are extracted while presidium interjections
(``<name>``) and audience reactions (``<kommentar>``) are dropped.

Cache-first (plan §8.1): downloaded XML lives in ``<project_dir>/daten/eingang/``
as ``btp_<wp>_<sitzung>.xml`` and is never re-downloaded. All network I/O is
isolated in the module-level ``_fetch_index`` / ``_download`` functions so tests
can monkeypatch them; the parser and cache logic never touch the network.

See docs/PROJEKTPLAN.md §8.1 and docs/dev/M4_CONTRACT.md §1.5.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import requests

from kodiak.i18n import t
from kodiak.importers.base import Document, ImportFehler, register_importer

# ---------------------------------------------------------------------------
# Open-data index endpoints.
#
# Verified live against www.bundestag.de on 2026-07-06: the Open Data page loads
# each per-Wahlperiode plenary-protocol list through an ajax "filterlist"
# endpoint. Requesting
#   /ajax/filterlist/de/services/opendata/<id>-<id>?limit=10&noFilterSet=true&offset=<n>
# returns an HTML fragment whose ``<a class="bt-link-dokument" href="…">`` links
# point at the protocol XML files (``…/resource/blob/<blob>/<wp><sitzung>.xml``).
# The server caps the page size at 10 regardless of ``limit`` and pages by item
# offset, so ``_fetch_index`` advances ``offset`` by the number of links returned
# until a page yields none. The numeric ids below are the content-element ids of
# the respective Wahlperiode sections; override via ``params["liste_urls"]`` if
# the portal restructures.
# ---------------------------------------------------------------------------
INDEX_URLS: dict[int, str] = {
    19: "https://www.bundestag.de/ajax/filterlist/de/services/opendata/543410-543410",
    20: "https://www.bundestag.de/ajax/filterlist/de/services/opendata/866354-866354",
    21: "https://www.bundestag.de/ajax/filterlist/de/services/opendata/1058442-1058442",
}

# Lowest Wahlperiode with structured open-data XML (plan §8.1).
MIN_WAHLPERIODE = 19

_BASE_URL = "https://www.bundestag.de"
_XML_HREF_RE = re.compile(r'href="([^"]+\.xml)"', re.IGNORECASE)
_INDEX_PAGE_SIZE = 10
_HTTP_TIMEOUT = 30


# ---------------------------------------------------------------------------
# Network I/O (isolated so tests can monkeypatch; never called in tests)
# ---------------------------------------------------------------------------
def _fetch_index(url: str) -> list[str]:
    """Return the plenary-protocol XML URLs listed by an open-data index URL.

    Pages through the ajax filterlist result set (10 items per page, advancing by
    the number of links returned) until a page yields no further XML links.
    Network-only; raises on HTTP/connection errors so ``load`` can fall back to
    the cache.
    """
    urls: list[str] = []
    seen: set[str] = set()
    offset = 0
    for _ in range(2000):  # hard safety cap (~20 000 sittings)
        sep = "&" if "?" in url else "?"
        page_url = f"{url}{sep}limit={_INDEX_PAGE_SIZE}&noFilterSet=true&offset={offset}"
        resp = requests.get(page_url, timeout=_HTTP_TIMEOUT)
        resp.raise_for_status()
        hrefs = [h for h in _XML_HREF_RE.findall(resp.text) if "/resource/blob/" in h]
        if not hrefs:
            break
        added = 0
        for href in hrefs:
            full = href if href.startswith("http") else _BASE_URL + href
            if full not in seen:
                seen.add(full)
                urls.append(full)
                added += 1
        offset += len(hrefs)
        if added == 0:
            break
    return urls


def _download(url: str, dest: Path) -> None:
    """Download ``url`` to ``dest`` (binary). Network-only; raises on failure."""
    resp = requests.get(url, timeout=_HTTP_TIMEOUT)
    resp.raise_for_status()
    dest.write_bytes(resp.content)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _sitzung_from_url(url: str, wp: int) -> str:
    """Derive the sitting number for the cache filename from an XML URL.

    Open-data files are named ``<wp><sitzung>.xml`` (e.g. ``20214.xml`` for WP 20,
    sitting 214); the leading Wahlperiode is stripped. Names that do not follow
    the convention fall back to the bare stem so the cache path stays unique.
    """
    stem = url.rsplit("/", 1)[-1]
    if stem.lower().endswith(".xml"):
        stem = stem[:-4]
    wps = str(wp)
    if stem.startswith(wps) and len(stem) > len(wps):
        return stem[len(wps):]
    return stem


def _norm(value: str) -> str:
    """Whitespace-collapse (incl. NBSP) and casefold for Fraktion comparison."""
    return " ".join(str(value).replace(" ", " ").split()).casefold()


def _to_iso(raw: str | None) -> str | None:
    """Convert a ``DD.MM.YYYY`` sitting date to ISO ``YYYY-MM-DD`` or ``None``."""
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%d.%m.%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _is_iso_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False


def _text_of(element: ET.Element) -> str:
    """Concatenate all descendant text of ``element`` and strip it."""
    return "".join(element.itertext()).strip()


@register_importer("bundestag_opendata")
class BundestagOpendataImporter:
    """Importer turning each ``<rede>`` of a plenary protocol into a Document."""

    # ------------------------------------------------------------------ #
    # Parameter validation                                               #
    # ------------------------------------------------------------------ #
    def _validate_params(self, params: dict) -> dict[str, Any]:
        """Validate ``params`` and return a normalized dict (localized errors)."""
        if not isinstance(params, dict):
            params = {}

        wp_raw = params.get("wahlperioden")
        if not isinstance(wp_raw, list) or not wp_raw:
            raise ImportFehler(t("error.importers.btp.wahlperioden_fehlt"))
        wahlperioden: list[int] = []
        for wert in wp_raw:
            if isinstance(wert, bool) or not isinstance(wert, int) or wert < MIN_WAHLPERIODE:
                raise ImportFehler(
                    t("error.importers.btp.wahlperiode_ungueltig", wert=wert)
                )
            wahlperioden.append(wert)

        von = params.get("von")
        bis = params.get("bis")
        for feld, wert in (("von", von), ("bis", bis)):
            if wert is not None and not (isinstance(wert, str) and _is_iso_date(wert)):
                raise ImportFehler(
                    t("error.importers.btp.datum_ungueltig", feld=feld, wert=wert)
                )

        fraktion = params.get("fraktion")
        fraktion = fraktion if isinstance(fraktion, str) and fraktion.strip() else None
        rolle = params.get("rolle")
        rolle = rolle if isinstance(rolle, str) and rolle.strip() else None

        max_sitzungen = params.get("max_sitzungen")
        if isinstance(max_sitzungen, bool) or not isinstance(max_sitzungen, int):
            max_sitzungen = None
        elif max_sitzungen < 0:
            max_sitzungen = None

        liste_urls: dict[int, str] = {}
        raw_urls = params.get("liste_urls")
        if isinstance(raw_urls, dict):
            for key, url in raw_urls.items():
                try:
                    liste_urls[int(key)] = str(url)
                except (TypeError, ValueError):
                    continue

        return {
            "wahlperioden": wahlperioden,
            "fraktion": fraktion,
            "von": von,
            "bis": bis,
            "rolle": rolle,
            "offline": bool(params.get("offline", False)),
            "max_sitzungen": max_sitzungen,
            "liste_urls": liste_urls,
        }

    # ------------------------------------------------------------------ #
    # Download / cache                                                   #
    # ------------------------------------------------------------------ #
    def _ensure_cache(self, p: dict, eingang: Path) -> Exception | None:
        """Download missing protocol XML into ``eingang``; return any network error.

        Existing files are never re-downloaded (cache-first). A network failure is
        not raised here: it is returned so the caller can proceed on whatever is
        cached and only surface the error when the cache is empty.
        """
        download_error: Exception | None = None
        for wp in p["wahlperioden"]:
            index_url = p["liste_urls"].get(wp) or INDEX_URLS.get(wp)
            if index_url is None:
                continue
            try:
                urls = _fetch_index(index_url)
            except Exception as exc:  # network / HTTP — fall back to cache
                download_error = exc
                continue
            for url in urls:
                sitzung = _sitzung_from_url(url, wp)
                dest = eingang / f"btp_{wp}_{sitzung}.xml"
                if dest.exists():
                    continue
                try:
                    _download(url, dest)
                except Exception as exc:  # keep going; other files may be cached
                    download_error = exc
        return download_error

    # ------------------------------------------------------------------ #
    # Parsing                                                            #
    # ------------------------------------------------------------------ #
    def _parse_datei(self, datei: Path) -> Iterator[Document]:
        """Yield one Document per non-empty speech in a single protocol file."""
        try:
            root = ET.parse(datei).getroot()
        except ET.ParseError as exc:
            raise ImportFehler(
                t("error.importers.btp.xml_ungueltig", datei=datei.name, fehler=exc)
            ) from exc

        kopf = root.find(".//kopfdaten")
        wp: int | None = None
        sitzung: int | str | None = None
        datum_iso: str | None = None
        if kopf is not None:
            nummer = kopf.find("plenarprotokoll-nummer")
            wp_text = (nummer.findtext("wahlperiode") if nummer is not None else None) \
                or kopf.findtext(".//wahlperiode")
            sitz_text = (nummer.findtext("sitzungsnr") if nummer is not None else None) \
                or kopf.findtext(".//sitzungsnr")
            if wp_text and wp_text.strip().isdigit():
                wp = int(wp_text.strip())
            datum_el = kopf.find(".//veranstaltungsdaten/datum")
            if datum_el is None:
                datum_el = kopf.find(".//datum")
            if datum_el is not None:
                datum_iso = _to_iso(datum_el.get("date") or datum_el.text)
            if sitz_text and sitz_text.strip():
                st = sitz_text.strip()
                sitzung = int(st) if st.isdigit() else st

        for rede in root.iter("rede"):
            doc = self._speech_to_document(rede, wp=wp, sitzung=sitzung, datum=datum_iso)
            if doc is not None:
                yield doc

    def _speech_to_document(
        self, rede: ET.Element, *, wp: int | None, sitzung: int | str | None, datum: str | None
    ) -> Document | None:
        """Extract lead-speaker text + metadata from one ``<rede>``.

        The active speaker is tracked across the direct children: the first
        ``<p klasse="redner">`` sets the lead; a later ``<p klasse="redner">`` with
        a different ``<redner id>`` or any ``<name>`` (presidium) switches away; a
        ``<p klasse="redner">`` with the lead's id switches back. Only ``<p>``
        (klasse != "redner") emitted while the lead is active are collected;
        ``<kommentar>`` is always skipped. Returns ``None`` for empty speeches.
        """
        lead_id: str | None = None
        lead_redner: ET.Element | None = None
        collecting = False
        paragraphs: list[str] = []

        for child in rede:
            tag = child.tag
            if tag == "p" and child.get("klasse") == "redner":
                redner = child.find("redner")
                rid = redner.get("id") if redner is not None else None
                if lead_id is None:
                    lead_id = rid
                    lead_redner = redner
                    collecting = True
                elif rid == lead_id:
                    collecting = True
                else:
                    collecting = False
            elif tag == "name":
                # Presidium interjection: switch away from the lead speaker.
                collecting = False
            elif tag == "kommentar":
                continue  # audience reaction, never the speaker's words
            elif tag == "p":
                if collecting:
                    absatz = _text_of(child)
                    if absatz:
                        paragraphs.append(absatz)

        text = "\n\n".join(paragraphs)
        if not text.strip():
            return None

        vorname = nachname = fraktion = rolle = redner_id = None
        if lead_redner is not None:
            redner_id = lead_redner.get("id")
            name = lead_redner.find("name")
            if name is not None:
                vorname = (name.findtext("vorname") or "").strip() or None
                nachname = (name.findtext("nachname") or "").strip() or None
                fraktion = (name.findtext("fraktion") or "").strip() or None
                rolle_el = name.find("rolle")
                if rolle_el is not None:
                    rolle = (rolle_el.findtext("rolle_lang")
                             or rolle_el.findtext("rolle_kurz")
                             or _text_of(rolle_el)) or None
                    rolle = rolle.strip() if rolle else None

        rede_id = rede.get("id") or ""
        voller_name = " ".join(part for part in (vorname, nachname) if part).strip()
        wp_label = wp if wp is not None else "?"
        sitz_label = sitzung if sitzung is not None else "?"

        if fraktion:
            title = f"{voller_name} ({fraktion}) — WP {wp_label}, Sitzung {sitz_label}"
        else:
            title = f"{voller_name} — WP {wp_label}, Sitzung {sitz_label}"
        title = title.strip()

        meta = {
            "wahlperiode": wp,
            "sitzung": sitzung,
            "redner_id": redner_id,
            "redner": voller_name or None,
            "fraktion": fraktion,
            "rolle": rolle,
        }
        return Document(
            source_id=f"btp-{wp_label}-{sitz_label}-{rede_id}",
            title=title,
            date=datum,
            text=text,
            meta=meta,
        )

    # ------------------------------------------------------------------ #
    # Filtering                                                          #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _passt(doc: Document, p: dict) -> bool:
        if p["fraktion"]:
            fraktion = doc.meta.get("fraktion")
            if fraktion is None or _norm(fraktion) != _norm(p["fraktion"]):
                return False
        if p["von"] and (doc.date is None or doc.date < p["von"]):
            return False
        if p["bis"] and (doc.date is None or doc.date > p["bis"]):
            return False
        if p["rolle"]:
            rolle = doc.meta.get("rolle")
            if rolle is None or p["rolle"].casefold() not in rolle.casefold():
                return False
        return True

    # ------------------------------------------------------------------ #
    # Public entry point                                                 #
    # ------------------------------------------------------------------ #
    def load(self, params: dict, *, project_dir: Path) -> Iterator[Document]:
        """Yield one :class:`Document` per matching speech across all sittings.

        Downloads missing protocol XML (unless ``offline``), then parses the cache
        under ``daten/eingang/``. Raises :class:`ImportFehler` on bad params,
        unparseable XML, a download failure with no usable cache, or an empty
        corpus.
        """
        p = self._validate_params(params)
        eingang = project_dir / "daten" / "eingang"
        eingang.mkdir(parents=True, exist_ok=True)

        download_error: Exception | None = None
        if not p["offline"]:
            download_error = self._ensure_cache(p, eingang)

        dateien: list[Path] = []
        for wp in p["wahlperioden"]:
            dateien.extend(sorted(eingang.glob(f"btp_{wp}_*.xml")))

        if not dateien:
            if download_error is not None:
                raise ImportFehler(
                    t(
                        "error.importers.btp.download_fehlgeschlagen",
                        fehler=download_error,
                    )
                )
            raise ImportFehler(t("error.importers.btp.keine_dateien"))

        if p["max_sitzungen"] is not None:
            dateien = dateien[: p["max_sitzungen"]]

        for datei in dateien:
            for doc in self._parse_datei(datei):
                if self._passt(doc, p):
                    yield doc
