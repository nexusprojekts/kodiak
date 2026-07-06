"""Reusable Streamlit section forms shared by the wizard and the settings page.

Each form follows one protocol (M2_CONTRACT §5.3): it renders its widgets
pre-filled from the passed ``Config``/codebook, exposes its own submit button
labeled ``submit_label``, and returns the updated object (a ``Config`` or, for
the codebook, YAML ``str``) when the user submits — otherwise ``None``. Config
updates are built with ``model_copy(update=...)`` / freshly constructed nested
models so shared state is never mutated in place.

``key_prefix`` namespaces every widget key so the same form can appear twice on
one page (wizard vs. settings). Because the settings page renders all seven
forms in one run under a single ``key_prefix``, every form additionally scopes
its keys with a short form tag (see ``_keyer``).

All user-facing text goes through ``kodiak.i18n.t`` with the §6 catalog keys;
no strings are hardcoded. This module is UI-only and may import streamlit.
"""

from __future__ import annotations

import itertools
import os
import re
from pathlib import Path
from typing import Callable

import pandas as pd
import streamlit as st

from kodiak.config import (
    AuswertungConfig,
    Beispiele,
    Codebuch,
    Config,
    ExterneReiheConfig,
    ImportConfig,
    Kategorie,
    KodiakError,
    KonfigurationsFehler,
    ModellConfig,
    ProjectPaths,
    ProjektConfig,
    PruefungConfig,
    RelevanzfilterConfig,
    SegmentierungConfig,
    Variable,
    codebuch_from_yaml,
    dump_codebuch_yaml,
)
from kodiak import coding
from kodiak.i18n import CATALOG, t
from kodiak.importers.base import available_importers, get_importer
from kodiak.prompts import build_system_prompt
from kodiak.segmenter import SegmentierungFehler, segment
from kodiak.ui import state

# Provider choices offered for *new* models. ``mock`` is intentionally not
# offered here (it is only produced by the CLI ``--mock`` flag); a pre-existing
# mock model is still shown so it round-trips (see ``modelle_form``).
_PROVIDERS: tuple[str, ...] = ("openai_compatible", "anthropic", "ollama")
_DEFAULT_FARBE = "#4C78A8"
# Default variable-name prefix offered by the multi-select helper (plan §7/4).
_MEHRFACH_DEFAULT_PREFIX = "thema"


def _keyer(key_prefix: str, form: str) -> Callable[..., str]:
    """Return a widget-key builder scoped to ``key_prefix`` and a form tag."""

    def key(*parts: object) -> str:
        return key_prefix + form + "__" + "__".join(str(p) for p in parts)

    return key


def _lines(text: str) -> list[str]:
    """Split a text area into a list of non-empty, stripped lines."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _eingang_files(paths: ProjectPaths) -> list[str]:
    """Sorted names of the files currently in ``daten/eingang/``."""
    if not paths.eingang.exists():
        return []
    return sorted(p.name for p in paths.eingang.iterdir() if p.is_file())


# --------------------------------------------------------------------------- #
# 1. Data source
# --------------------------------------------------------------------------- #
def datenquelle_form(
    config: Config, *, paths: ProjectPaths, submit_label: str, key_prefix: str = ""
) -> Config | None:
    key = _keyer(key_prefix, "ds")

    importers = available_importers()
    current = config.import_.importer if config.import_ else None
    # Default to generic_csv (the CSV onboarding path) when nothing is configured
    # yet; the registry also holds bundestag_opendata, which alphabetically
    # precedes generic_csv, so index 0 is not a sensible default.
    if current in importers:
        idx = importers.index(current)
    elif "generic_csv" in importers:
        idx = importers.index("generic_csv")
    else:
        idx = 0
    importer = st.selectbox(
        t("ui.wizard.step2.importer"), importers, index=idx, key=key("importer")
    ) if importers else None
    # Show the importer description caption whenever the catalog carries one
    # (generic_csv, txt_folder, docx_folder); importers without a description
    # key — e.g. bundestag_opendata — show nothing (never the ⟪…⟫ sentinel).
    if importer is not None:
        desc_key = f"ui.wizard.step2.importer_{importer}"
        if desc_key in CATALOG:
            st.caption(t(desc_key))

    # File upload into daten/eingang/.
    uploaded = st.file_uploader(t("ui.wizard.step2.upload"), key=key("upload"))
    if uploaded is not None:
        paths.eingang.mkdir(parents=True, exist_ok=True)
        (paths.eingang / uploaded.name).write_bytes(uploaded.getvalue())
        st.success(t("ui.wizard.step2.uploaded", name=uploaded.name))

    # Live file list with a refresh button (the click just reruns the script).
    files = _eingang_files(paths)
    st.button(t("ui.common.refresh"), key=key("refresh"))
    if files:
        st.write(t("ui.wizard.step2.files_found"))
        for name in files:
            st.write(f"- {name}")
    else:
        st.info(t("ui.wizard.step2.no_files", path=paths.eingang))

    params: dict = dict(config.import_.params) if config.import_ else {}

    if importer == "generic_csv":
        params = _generic_csv_mapping(paths, files, params, key)

    if st.button(submit_label, key=key("submit")):
        if importer is None:
            return None
        return config.model_copy(
            update={"import_": ImportConfig(importer=importer, params=params)}
        )
    return None


def _generic_csv_mapping(paths, files, params_in, key) -> dict:
    """Render the generic_csv column mapping + test import; return its params."""
    if not files:
        return {}

    spalten = dict(params_in.get("spalten", {}))
    # Recover the previously configured file name from the stored datei path.
    prev_name = Path(params_in["datei"]).name if params_in.get("datei") else None
    file_idx = files.index(prev_name) if prev_name in files else 0
    datei_name = st.selectbox(
        t("ui.wizard.step2.datei"), files, index=file_idx, key=key("datei")
    )
    csv_path = paths.eingang / datei_name

    try:
        columns = list(pd.read_csv(csv_path, nrows=0).columns)
    except Exception as exc:  # unreadable / not a CSV -> report and stop mapping
        st.error(t("error.generic_csv.file_unreadable", path=csv_path, exc=exc))
        return {}
    if not columns:
        return {}

    st.subheader(t("ui.wizard.step2.mapping_header"))

    def _col_index(name: str | None, fallback: int) -> int:
        return columns.index(name) if name in columns else fallback

    col_id = st.selectbox(
        t("ui.wizard.step2.col_id"), columns,
        index=_col_index(spalten.get("id"), 0), key=key("col_id"),
    )
    text_default = _col_index(spalten.get("text"), columns.index("text") if "text" in columns else 0)
    col_text = st.selectbox(
        t("ui.wizard.step2.col_text"), columns, index=text_default, key=key("col_text")
    )
    datum_options = [t("ui.common.none_option"), *columns]
    datum_idx = datum_options.index(spalten["datum"]) if spalten.get("datum") in columns else 0
    col_datum = st.selectbox(
        t("ui.wizard.step2.col_datum"), datum_options, index=datum_idx, key=key("col_datum")
    )
    meta_default = [c for c in spalten.get("meta", []) if c in columns]
    col_meta = st.multiselect(
        t("ui.wizard.step2.col_meta"), columns, default=meta_default, key=key("col_meta")
    )

    mapping: dict = {"id": col_id, "text": col_text}
    if col_datum != t("ui.common.none_option"):
        mapping["datum"] = col_datum
    if col_meta:
        mapping["meta"] = list(col_meta)
    params = {"datei": f"daten/eingang/{datei_name}", "spalten": mapping}

    if st.button(t("ui.wizard.step2.test_import"), key=key("test_import")):
        _run_test_import(params, paths)

    return params


def _run_test_import(params: dict, paths: ProjectPaths) -> None:
    """Read up to 10 documents for a preview. Never writes to the database.

    The column mapping UI in M2 only exists for ``generic_csv``.
    """
    try:
        gen = get_importer("generic_csv").load(params, project_dir=paths.root)
        docs = list(itertools.islice(gen, 10))
    except KodiakError as exc:
        st.error(str(exc))
        return
    if not docs:
        st.warning(t("ui.wizard.step2.test_import_empty"))
        return
    st.write(t("ui.wizard.step2.test_import_result", n=len(docs)))
    rows = [
        {"source_id": d.source_id, "date": d.date, "text": (d.text or "")[:200]}
        for d in docs
    ]
    st.dataframe(pd.DataFrame(rows))


# --------------------------------------------------------------------------- #
# 2. Segmentation & relevance filter
# --------------------------------------------------------------------------- #
def segmentierung_form(
    config: Config,
    *,
    paths: ProjectPaths,
    db,
    submit_label: str,
    key_prefix: str = "",
) -> Config | None:
    key = _keyer(key_prefix, "seg")
    seg_cfg = config.segmentierung

    strat_options = ["ganzer_text", "absaetze", "regex"]
    strat_labels = {
        "ganzer_text": t("ui.wizard.step3.strat_ganzer_text"),
        "absaetze": t("ui.wizard.step3.strat_absaetze"),
        "regex": t("ui.wizard.step3.strat_regex"),
    }
    idx = strat_options.index(seg_cfg.strategie) if seg_cfg.strategie in strat_options else 0
    strategie = st.selectbox(
        t("ui.wizard.step3.strategie"), strat_options, index=idx,
        format_func=lambda x: strat_labels[x], key=key("strat"),
    )
    # zusammenhaengend is visible but disabled (available from v2).
    st.checkbox(
        t("ui.wizard.step3.strat_zusammenhaengend_v2"),
        value=False, disabled=True, key=key("zus_disabled"),
    )

    min_zeichen = int(
        st.number_input(
            t("ui.wizard.step3.min_zeichen"), min_value=1,
            value=int(seg_cfg.min_zeichen), step=1, key=key("min_zeichen"),
        )
    )
    regex = None
    if strategie == "regex":
        regex = st.text_input(
            t("ui.wizard.step3.regex"), value=seg_cfg.regex or "", key=key("regex")
        )

    docs = _preview_documents(config, paths, db)
    _segmentation_preview(docs, strategie, min_zeichen, regex, key)

    rel = _relevance_filter(config, docs, strategie, min_zeichen, regex, key)

    if st.button(submit_label, key=key("submit")):
        try:
            new_seg = SegmentierungConfig(
                strategie=strategie, min_zeichen=min_zeichen, regex=regex or None
            )
        except ValueError as exc:  # pydantic ValidationError is a ValueError subclass
            st.error(str(exc))
            return None
        return config.model_copy(update={"segmentierung": new_seg, "relevanzfilter": rel})
    return None


def _preview_documents(config, paths, db, limit: int = 10) -> list[tuple[str, str]]:
    """Return up to ``limit`` (label, text) pairs from the DB or a test import."""
    docs: list[tuple[str, str]] = []
    if db is not None and db.count_documents() > 0:
        for row in db.iter_documents():
            if len(docs) >= limit:
                break
            docs.append((str(row["source_id"]), row["text"] or ""))
        return docs
    if config.import_ is not None:
        try:
            gen = get_importer(config.import_.importer).load(
                config.import_.params, project_dir=paths.root
            )
            for d in itertools.islice(gen, limit):
                docs.append((d.source_id, d.text or ""))
        except KodiakError:
            pass
    return docs


def _segmentation_preview(docs, strategie, min_zeichen, regex, key) -> None:
    st.subheader(t("ui.wizard.step3.preview_header"))
    if not docs:
        st.info(t("ui.wizard.step3.preview_unavailable"))
        return
    labels = [label for label, _ in docs]
    chosen = st.selectbox(t("ui.wizard.step3.preview_doc"), labels, key=key("prev_doc"))
    text = dict(docs).get(chosen, "")
    try:
        segs = segment(text, strategie, min_zeichen=min_zeichen, regex=regex or None)
    except SegmentierungFehler as exc:
        st.error(str(exc))
        return
    st.write(t("ui.wizard.step3.preview_result", n=len(segs)))
    rows = [
        {"pos": s.position, "range": f"{s.char_start}:{s.char_end}", "text": s.text[:200]}
        for s in segs[:5]
    ]
    if rows:
        st.dataframe(pd.DataFrame(rows))


def _relevance_filter(config, docs, strategie, min_zeichen, regex, key) -> RelevanzfilterConfig:
    rf = config.relevanzfilter
    st.subheader(t("ui.wizard.step3.filter_header"))
    aktiv = st.checkbox(
        t("ui.wizard.step3.filter_aktiv"), value=rf.aktiv, key=key("f_aktiv")
    )
    st.caption(t("ui.wizard.step3.filter_info"))

    methode_options = ["schlagwoerter", "llm", "beides"]
    methode_labels = {
        "schlagwoerter": t("ui.wizard.step3.methode_schlagwoerter"),
        "llm": t("ui.wizard.step3.methode_llm"),
        "beides": t("ui.wizard.step3.methode_beides"),
    }
    m_idx = methode_options.index(rf.methode) if rf.methode in methode_options else 0
    methode = st.selectbox(
        t("ui.wizard.step3.methode"), methode_options, index=m_idx,
        format_func=lambda x: methode_labels[x], key=key("f_methode"),
    )
    schlagwoerter_text = st.text_area(
        t("ui.wizard.step3.schlagwoerter"),
        value="\n".join(rf.schlagwoerter), key=key("f_schlag"),
    )
    modell = st.text_input(
        t("ui.wizard.step3.filter_modell"), value=rf.modell or "", key=key("f_modell")
    )

    if st.button(t("ui.wizard.step3.keyword_preview"), key=key("f_preview")):
        _keyword_preview(docs, strategie, min_zeichen, regex, schlagwoerter_text)

    return RelevanzfilterConfig(
        aktiv=aktiv,
        methode=methode,
        schlagwoerter=_lines(schlagwoerter_text),
        modell=modell or None,
    )


def _keyword_preview(docs, strategie, min_zeichen, regex, schlagwoerter_text) -> None:
    keywords = [w.lower() for w in _lines(schlagwoerter_text)]
    all_segs = []
    for _, text in docs:
        try:
            all_segs.extend(segment(text, strategie, min_zeichen=min_zeichen, regex=regex or None))
        except SegmentierungFehler:
            pass
    total = len(all_segs)
    hits = sum(
        1 for s in all_segs if any(kw in s.text.lower() for kw in keywords)
    ) if keywords else 0
    pct = round(hits / total * 100) if total else 0
    st.info(t("ui.wizard.step3.keyword_result", hits=hits, total=total, pct=pct))


# --------------------------------------------------------------------------- #
# 3. Codebook (form editor + YAML tabs)
# --------------------------------------------------------------------------- #
def codebuch_form(
    codebuch_raw: str | None, *, paths: ProjectPaths, submit_label: str, key_prefix: str = ""
) -> str | None:
    key = _keyer(key_prefix, "cb")
    st.caption(t("ui.wizard.step4.new_version_hint"))

    struct_key = key("struct")
    if struct_key not in st.session_state:
        st.session_state[struct_key] = _init_cb_struct(codebuch_raw)
    struct = st.session_state[struct_key]

    # Rendered before the tabs so a click can still update the YAML tab's
    # widget session value (widgets must not be instantiated yet at that point).
    _mehrfach_helper(struct, codebuch_raw, key)

    tab_editor, tab_yaml = st.tabs(
        [t("ui.wizard.step4.tab_editor"), t("ui.wizard.step4.tab_yaml")]
    )

    result: str | None = None
    with tab_editor:
        result = _codebuch_editor_tab(struct, submit_label, key)
    with tab_yaml:
        yaml_result = _codebuch_yaml_tab(codebuch_raw, submit_label, key)
        if yaml_result is not None:
            result = yaml_result
    return result


def _init_cb_struct(codebuch_raw: str | None) -> dict:
    struct: dict = {"kontext": "", "variablen": [], "_next": 1}
    if not codebuch_raw:
        return struct
    try:
        cb = codebuch_from_yaml(codebuch_raw)
    except KonfigurationsFehler:
        return struct
    struct["kontext"] = cb.kontext
    for v in cb.variablen:
        var = _blank_variable(struct)
        var.update(name=v.name, typ=v.typ, beschreibung=v.beschreibung or "")
        for kat in v.kategorien:
            cat = _blank_category(struct)
            cat.update(
                wert=kat.wert,
                label=kat.label,
                farbe=kat.farbe or _DEFAULT_FARBE,
                definition=kat.definition or "",
                abgrenzung=kat.abgrenzung or "",
                positiv="\n".join(kat.beispiele.positiv),
                negativ="\n".join(kat.beispiele.negativ),
            )
            var["kategorien"].append(cat)
        struct["variablen"].append(var)
    return struct


def _blank_variable(struct: dict) -> dict:
    vid = struct["_next"]
    struct["_next"] += 1
    return {"id": vid, "name": "", "typ": "nominal", "beschreibung": "", "kategorien": []}


def _blank_category(struct: dict) -> dict:
    cid = struct["_next"]
    struct["_next"] += 1
    return {
        "id": cid, "wert": "", "label": "", "farbe": _DEFAULT_FARBE,
        "definition": "", "abgrenzung": "", "positiv": "", "negativ": "",
    }


def _mehrfach_helper(struct: dict, codebuch_raw: str | None, key) -> None:
    """Multi-select helper: one binary yes/no variable per listed category.

    Comfort function from plan §7 step 4 ("Mehrfachnennung"): instead of one
    multi-value variable (incompatible with per-variable alpha), each category
    becomes its own nominal ja/nein variable. Generated variables are appended
    to BOTH drafts this form edits — the editor struct and the YAML tab text —
    so whichever tab the user submits carries them. Definitions are left empty
    on purpose (the quality warning nudges the user to fill them). Nothing is
    saved here; the normal submit flow stays authoritative.
    """
    with st.expander(t("ui.wizard.step4.mehrfach_titel"), expanded=False):
        st.caption(t("ui.wizard.step4.mehrfach_help"))
        prefix = st.text_input(
            t("ui.wizard.step4.mehrfach_prefix"),
            value=_MEHRFACH_DEFAULT_PREFIX,
            key=key("mf_prefix"),
        )
        kategorien_text = st.text_area(
            t("ui.wizard.step4.mehrfach_kategorien"), key=key("mf_kategorien")
        )
        if not st.button(
            t("ui.wizard.step4.mehrfach_erzeugen"), key=key("mf_erzeugen")
        ):
            return

        yaml_key = key("yaml")
        current_yaml = st.session_state.get(yaml_key)
        if current_yaml is None:
            current_yaml = codebuch_raw or ""

        names = _mehrfach_names(
            prefix, kategorien_text, existing=_variable_names(struct, current_yaml)
        )
        if names:
            st.session_state[yaml_key] = _mehrfach_append_yaml(current_yaml, names)
            for name in names:
                _mehrfach_append_struct(struct, name)
        st.success(t("ui.wizard.step4.mehrfach_erzeugt", n=len(names)))


def _variable_names(struct: dict, yaml_text: str) -> set[str]:
    """Variable names present in either draft (editor struct or YAML text).

    The YAML side is scanned with a tolerant regex (works for unparseable
    mid-edit drafts too); quoting around the name is stripped.
    """
    names = {v["name"] for v in struct["variablen"] if v["name"]}
    for match in re.findall(r"^[ \t]*-\s*name\s*:\s*(\S+)", yaml_text, re.M):
        names.add(match.strip("\"'"))
    return names


def _mehrfach_slug(text: str) -> str:
    """Lowercase; runs of non-[a-z0-9_] become one ``_``; stripped."""
    slug = re.sub(r"[^a-z0-9_]+", "_", text.lower())
    return re.sub(r"_+", "_", slug).strip("_")


def _mehrfach_names(prefix: str, kategorien_text: str, *, existing: set[str]) -> list[str]:
    """Unique new variable names for the listed categories (collisions skipped)."""
    prefix_slug = _mehrfach_slug(prefix)
    seen = set(existing)
    names: list[str] = []
    for line in _lines(kategorien_text):
        slug = _mehrfach_slug(line)
        if not slug:
            continue
        name = f"{prefix_slug}_{slug}" if prefix_slug else slug
        if name in seen:
            continue  # collides with an existing variable or an earlier line
        seen.add(name)
        names.append(name)
    return names


def _mehrfach_block(name: str, indent: str) -> str:
    """One generated ja/nein variable as a YAML list-item block."""
    i = indent
    return (
        f"{i}- name: {name}\n"
        f"{i}  typ: nominal\n"
        f"{i}  kategorien:\n"
        f"{i}    - wert: ja\n"
        f"{i}      label: Ja\n"
        f'{i}      definition: ""\n'
        f"{i}    - wert: nein\n"
        f"{i}      label: Nein\n"
        f'{i}      definition: ""\n'
    )


def _mehrfach_append_yaml(current: str, names: list[str]) -> str:
    """Append the generated variable blocks to the YAML draft text.

    The list-item indentation is taken from the draft's first ``- name:`` line
    (hand-written codebooks indent by two spaces, ``dump_codebuch_yaml`` output
    by zero — sibling items must match). An empty draft gets a fresh
    ``variablen:`` section; a draft missing the key gets one appended.
    """
    text = current.rstrip("\n")
    match = re.search(r"^([ \t]*)-\s*name\s*:", text, re.M)
    indent = match.group(1) if match else "  "
    blocks = "".join(_mehrfach_block(name, indent) for name in names)
    if not text.strip():
        return "variablen:\n" + blocks
    if re.search(r"^variablen\s*:", text, re.M) is None:
        return text + "\nvariablen:\n" + blocks
    return text + "\n" + blocks


def _mehrfach_append_struct(struct: dict, name: str) -> None:
    """Append one generated ja/nein variable to the editor-tab struct."""
    var = _blank_variable(struct)
    var["name"] = name
    for wert, label in (("ja", "Ja"), ("nein", "Nein")):
        cat = _blank_category(struct)
        cat.update(wert=wert, label=label)
        var["kategorien"].append(cat)
    struct["variablen"].append(var)


def _codebuch_editor_tab(struct: dict, submit_label: str, key) -> str | None:
    struct["kontext"] = st.text_area(
        t("ui.wizard.step4.kontext"), value=struct["kontext"], key=key("kontext")
    )

    st.subheader(t("ui.wizard.step4.variables"))
    if st.button(t("ui.wizard.step4.add_variable"), key=key("add_var")):
        struct["variablen"].append(_blank_variable(struct))
        st.rerun()

    remove_var: int | None = None
    for var in struct["variablen"]:
        vid = var["id"]
        with st.expander(var["name"] or t("ui.wizard.step4.var_name"), expanded=False):
            var["name"] = st.text_input(
                t("ui.wizard.step4.var_name"), value=var["name"], key=key("v", vid, "name")
            )
            typ_options = ["nominal", "ordinal"]
            var["typ"] = st.selectbox(
                t("ui.wizard.step4.var_typ"), typ_options,
                index=typ_options.index(var["typ"]), key=key("v", vid, "typ"),
            )
            var["beschreibung"] = st.text_input(
                t("ui.wizard.step4.var_beschreibung"),
                value=var["beschreibung"], key=key("v", vid, "besch"),
            )
            _render_categories(struct, var, key)
            if st.button(t("ui.common.remove"), key=key("v", vid, "rm")):
                remove_var = vid
    if remove_var is not None:
        struct["variablen"] = [v for v in struct["variablen"] if v["id"] != remove_var]
        st.rerun()

    _quality_and_preview(struct, key, tag="editor")

    if st.button(submit_label, key=key("submit_editor")):
        try:
            cb = _build_codebuch(struct)
        except ValueError as exc:
            st.error(str(exc))
            return None
        return dump_codebuch_yaml(cb)
    return None


def _render_categories(struct: dict, var: dict, key) -> None:
    st.markdown("**" + t("ui.wizard.step4.categories") + "**")
    vid = var["id"]
    if st.button(t("ui.wizard.step4.add_category"), key=key("v", vid, "add_cat")):
        var["kategorien"].append(_blank_category(struct))
        st.rerun()

    remove_cat: int | None = None
    for cat in var["kategorien"]:
        cid = cat["id"]
        if var["typ"] == "ordinal":
            try:
                wv = int(cat["wert"])
            except (ValueError, TypeError):
                wv = 0
            cat["wert"] = int(
                st.number_input(
                    t("ui.wizard.step4.cat_wert"), value=wv, step=1, key=key("c", cid, "wert_i")
                )
            )
        else:
            cat["wert"] = st.text_input(
                t("ui.wizard.step4.cat_wert"), value=str(cat["wert"]), key=key("c", cid, "wert_s")
            )
        cat["label"] = st.text_input(
            t("ui.wizard.step4.cat_label"), value=cat["label"], key=key("c", cid, "label")
        )
        cat["farbe"] = st.color_picker(
            t("ui.wizard.step4.cat_farbe"), value=cat["farbe"] or _DEFAULT_FARBE,
            key=key("c", cid, "farbe"),
        )
        cat["definition"] = st.text_area(
            t("ui.wizard.step4.cat_definition"), value=cat["definition"], key=key("c", cid, "def")
        )
        cat["abgrenzung"] = st.text_area(
            t("ui.wizard.step4.cat_abgrenzung"), value=cat["abgrenzung"], key=key("c", cid, "abg")
        )
        cat["positiv"] = st.text_area(
            t("ui.wizard.step4.beispiele_positiv"), value=cat["positiv"], key=key("c", cid, "pos")
        )
        cat["negativ"] = st.text_area(
            t("ui.wizard.step4.beispiele_negativ"), value=cat["negativ"], key=key("c", cid, "neg")
        )
        if st.button(t("ui.common.remove"), key=key("c", cid, "rm")):
            remove_cat = cid
    if remove_cat is not None:
        var["kategorien"] = [c for c in var["kategorien"] if c["id"] != remove_cat]
        st.rerun()


def _build_codebuch(struct: dict) -> Codebuch:
    variablen = []
    for var in struct["variablen"]:
        kats = []
        for cat in var["kategorien"]:
            wert: int | str = cat["wert"]
            if var["typ"] == "ordinal":
                wert = int(cat["wert"])
            kats.append(
                Kategorie(
                    wert=wert,
                    label=cat["label"],
                    farbe=cat["farbe"] or None,
                    definition=cat["definition"] or None,
                    abgrenzung=cat["abgrenzung"] or None,
                    beispiele=Beispiele(
                        positiv=_lines(cat["positiv"]), negativ=_lines(cat["negativ"])
                    ),
                )
            )
        variablen.append(
            Variable(
                name=var["name"],
                typ=var["typ"],
                beschreibung=var["beschreibung"] or None,
                kategorien=kats,
            )
        )
    return Codebuch(kontext=struct["kontext"], variablen=variablen)


def _quality_and_preview(struct_or_cb, key, *, tag: str) -> None:
    """Show the quality warning and prompt preview for a codebook.

    ``struct_or_cb`` is either the editor struct (built into a model here) or an
    already-validated :class:`Codebuch`.
    """
    if isinstance(struct_or_cb, Codebuch):
        cb = struct_or_cb
    else:
        try:
            cb = _build_codebuch(struct_or_cb)
        except ValueError:
            cb = None

    if cb is not None:
        missing = _quality_issues(cb)
        if missing:
            st.warning(t("ui.wizard.step4.quality_warning", details=", ".join(missing)))
        with st.expander(t("ui.wizard.step4.prompt_preview")):
            st.code(build_system_prompt(cb))


def _quality_issues(cb: Codebuch) -> list[str]:
    """Return ``var/label`` labels of categories missing quality backbone."""
    issues: list[str] = []
    for v in cb.variablen:
        for kat in v.kategorien:
            if not kat.definition or not kat.abgrenzung or not kat.beispiele.positiv:
                issues.append(f"{v.name}/{kat.label}")
    return issues


def _codebuch_yaml_tab(codebuch_raw: str | None, submit_label: str, key) -> str | None:
    text = st.text_area(
        t("ui.wizard.step4.yaml_input"), value=codebuch_raw or "", height=320, key=key("yaml")
    )
    if st.button(t("ui.wizard.step4.validate"), key=key("validate")):
        try:
            cb = codebuch_from_yaml(text)
            st.success(t("ui.wizard.step4.yaml_valid", n_vars=len(cb.variablen)))
            _quality_and_preview(cb, key, tag="yaml")
        except KonfigurationsFehler as exc:
            st.error(str(exc))

    if st.button(submit_label, key=key("submit_yaml")):
        return text
    return None


# --------------------------------------------------------------------------- #
# 4. Models
# --------------------------------------------------------------------------- #
def modelle_form(
    config: Config, *, paths: ProjectPaths, submit_label: str, key_prefix: str = ""
) -> Config | None:
    key = _keyer(key_prefix, "mdl")
    st.caption(t("ui.wizard.step5.intro"))

    struct_key = key("struct")
    if struct_key not in st.session_state:
        st.session_state[struct_key] = _init_models_struct(config)
    struct = st.session_state[struct_key]

    # Add-model button first so a click reflects in the same run (no rerun needed).
    if st.button(t("ui.wizard.step5.add_header"), key=key("add_model")):
        struct["modelle"].append(_blank_model(struct))

    st.subheader(t("ui.wizard.step5.configured"))
    n_active = _render_models(struct, paths, key)

    if n_active == 0:
        st.error(t("ui.wizard.step5.warn_none"))
    elif n_active < 3:
        st.warning(t("ui.wizard.step5.warn_few"))

    if st.button(submit_label, key=key("submit")):
        try:
            modelle = [_build_modell(m) for m in struct["modelle"] if _model_filled(m)]
        except ValueError as exc:
            st.error(str(exc))
            return None
        return config.model_copy(update={"modelle": modelle})
    return None


def _init_models_struct(config: Config) -> dict:
    struct: dict = {"modelle": [], "_next": 1}
    for m in config.modelle:
        entry = _blank_model(struct)
        entry.update(
            name=m.name,
            provider=m.provider,
            modell_id=m.modell_id or "",
            base_url=m.base_url or "",
            key_env=m.key_env or "",
            temperature=float(m.temperature),
            # seed is carried verbatim (int or None) so a per-model seed — incl.
            # a deliberate None that disables the fixed seed — survives a form
            # save instead of being reset to the default 42 (plan §8.4).
            seed=m.seed,
            max_parallel=int(m.max_parallel),
            preis_prompt=float(m.preis_prompt_eur_pro_1k or 0.0),
            preis_completion=float(m.preis_completion_eur_pro_1k or 0.0),
            aktiv=bool(m.aktiv),
        )
        struct["modelle"].append(entry)
    return struct


def _blank_model(struct: dict) -> dict:
    mid = struct["_next"]
    struct["_next"] += 1
    return {
        "id": mid, "name": "", "provider": _PROVIDERS[0], "modell_id": "",
        "base_url": "", "key_env": "", "temperature": 0.0, "seed": 42,
        "max_parallel": 4, "preis_prompt": 0.0, "preis_completion": 0.0,
        "aktiv": True,
    }


def _model_filled(m: dict) -> bool:
    return bool((m["name"] or "").strip() or (m["modell_id"] or "").strip())


def _render_models(struct: dict, paths: ProjectPaths, key) -> int:
    n_active = 0
    remove_id: int | None = None
    for m in struct["modelle"]:
        mid = m["id"]
        with st.expander(m["name"] or t("ui.wizard.step5.name"), expanded=True):
            m["name"] = st.text_input(
                t("ui.wizard.step5.name"), value=m["name"], key=key("m", mid, "name")
            )
            # Keep a pre-existing (e.g. mock) provider selectable while not
            # offering it for brand-new models.
            options = list(_PROVIDERS)
            if m["provider"] not in options:
                options = [m["provider"], *options]
            m["provider"] = st.selectbox(
                t("ui.wizard.step5.provider"), options,
                index=options.index(m["provider"]), key=key("m", mid, "prov"),
            )
            if m["provider"] == "openai_compatible":
                m["base_url"] = st.text_input(
                    t("ui.wizard.step5.base_url"), value=m["base_url"], key=key("m", mid, "url")
                )
            m["modell_id"] = st.text_input(
                t("ui.wizard.step5.modell_id"), value=m["modell_id"], key=key("m", mid, "mid")
            )
            m["key_env"] = st.text_input(
                t("ui.wizard.step5.key_env"), value=m["key_env"], key=key("m", mid, "kenv")
            )
            pw = st.text_input(
                t("ui.wizard.step5.key_value"), value="", type="password", key=key("m", mid, "pw")
            )
            if pw and m["key_env"]:
                state.write_env_key(paths.root / ".env", m["key_env"], pw)
            if m["provider"] == "ollama":
                st.caption(t("ui.wizard.step5.ollama_hint"))

            m["temperature"] = float(
                st.number_input(
                    t("ui.wizard.step5.temperature"), min_value=0.0, value=float(m["temperature"]),
                    step=0.1, key=key("m", mid, "temp"),
                )
            )
            m["max_parallel"] = int(
                st.number_input(
                    t("ui.wizard.step5.max_parallel"), min_value=1, value=int(m["max_parallel"]),
                    step=1, key=key("m", mid, "par"),
                )
            )
            m["preis_prompt"] = float(
                st.number_input(
                    t("ui.wizard.step5.preis_prompt"), min_value=0.0, value=float(m["preis_prompt"]),
                    step=0.01, format="%.4f", key=key("m", mid, "pp"),
                )
            )
            m["preis_completion"] = float(
                st.number_input(
                    t("ui.wizard.step5.preis_completion"), min_value=0.0,
                    value=float(m["preis_completion"]), step=0.01, format="%.4f",
                    key=key("m", mid, "pc"),
                )
            )
            m["aktiv"] = st.checkbox(
                t("ui.common.active"), value=m["aktiv"], key=key("m", mid, "aktiv")
            )
            if m["aktiv"]:
                n_active += 1

            if st.button(t("ui.wizard.step5.test"), key=key("m", mid, "test")):
                _test_connection(m)
            if st.button(t("ui.common.remove"), key=key("m", mid, "rm")):
                remove_id = mid
    if remove_id is not None:
        struct["modelle"] = [m for m in struct["modelle"] if m["id"] != remove_id]
        st.rerun()
    return n_active


def _build_modell(m: dict) -> ModellConfig:
    return ModellConfig(
        name=m["name"],
        provider=m["provider"],
        modell_id=m["modell_id"] or None,
        base_url=(m["base_url"] or None) if m["provider"] == "openai_compatible" else None,
        key_env=m["key_env"] or None,
        temperature=m["temperature"],
        seed=m.get("seed", 42),
        max_parallel=m["max_parallel"],
        preis_prompt_eur_pro_1k=m["preis_prompt"] or None,
        preis_completion_eur_pro_1k=m["preis_completion"] or None,
        aktiv=m["aktiv"],
    )


def _test_connection(m: dict) -> None:
    try:
        modell = _build_modell(m)
    except ValueError as exc:
        st.error(t("ui.wizard.step5.test_fail", message=str(exc)))
        return
    ok, detail = coding.test_connection(modell, env=os.environ)
    if ok:
        st.success(t("ui.wizard.step5.test_ok", model=modell.modell_id or modell.name))
    else:
        st.error(t("ui.wizard.step5.test_fail", message=detail))


# --------------------------------------------------------------------------- #
# 5. Reliability & review
# --------------------------------------------------------------------------- #
def pruefung_form(
    config: Config, *, submit_label: str, key_prefix: str = ""
) -> Config | None:
    key = _keyer(key_prefix, "prf")
    p = config.pruefung
    filter_active = bool(config.relevanzfilter and config.relevanzfilter.aktiv)

    stichprobe = float(
        st.number_input(
            t("ui.wizard.step6.stichprobe"), min_value=0.0, max_value=100.0,
            value=float(p.stichprobe_prozent), step=1.0, key=key("stichprobe"),
        )
    )
    min_n = int(
        st.number_input(
            t("ui.wizard.step6.min_n"), min_value=0,
            value=int(p.stichprobe_min_n), step=1,
            help=t("ui.wizard.step6.min_n_help"), key=key("min_n"),
        )
    )

    # M4: the discarded-segments validation sample (plan §8.3). Only relevant —
    # and thus only shown — when the relevance filter is active. Values round-trip
    # unchanged when the filter is off.
    gefiltert_prozent = float(p.gefiltert_prozent)
    gefiltert_min_n = int(p.gefiltert_min_n)
    if filter_active:
        gefiltert_prozent = float(
            st.number_input(
                t("ui.wizard.step6.gefiltert_prozent"), min_value=0.0, max_value=100.0,
                value=float(p.gefiltert_prozent), step=1.0,
                help=t("ui.wizard.step6.gefiltert_hilfe"), key=key("gef_prozent"),
            )
        )
        gefiltert_min_n = int(
            st.number_input(
                t("ui.wizard.step6.gefiltert_min_n"), min_value=0,
                value=int(p.gefiltert_min_n), step=1,
                help=t("ui.wizard.step6.gefiltert_hilfe"), key=key("gef_min_n"),
            )
        )

    dissens = st.checkbox(
        t("ui.wizard.step6.dissens"), value=p.dissens_faelle_einschliessen, key=key("dissens")
    )
    blind = st.checkbox(t("ui.wizard.step6.blind"), value=p.blind, key=key("blind"))
    wiederholungen = int(
        st.number_input(
            t("ui.wizard.step6.wiederholungen"), min_value=1,
            value=int(config.codierung.wiederholungen), step=1, key=key("wied"),
        )
    )

    if st.button(submit_label, key=key("submit")):
        pruefung = PruefungConfig(
            stichprobe_prozent=stichprobe,
            stichprobe_min_n=min_n,
            dissens_faelle_einschliessen=dissens,
            blind=blind,
            gefiltert_prozent=gefiltert_prozent,
            gefiltert_min_n=gefiltert_min_n,
        )
        codierung = config.codierung.model_copy(update={"wiederholungen": wiederholungen})
        return config.model_copy(update={"pruefung": pruefung, "codierung": codierung})
    return None


# --------------------------------------------------------------------------- #
# 6. Analysis (time unit + external series)
# --------------------------------------------------------------------------- #
def auswertung_form(
    config: Config, *, paths: ProjectPaths, submit_label: str, key_prefix: str = ""
) -> Config | None:
    key = _keyer(key_prefix, "ausw")
    a = config.auswertung

    ze_options = ["keine", "woche", "monat", "quartal", "jahr"]
    ze_labels = {
        "keine": t("ui.wizard.step7.ze_keine"),
        "woche": t("ui.wizard.step7.ze_woche"),
        "monat": t("ui.wizard.step7.ze_monat"),
        "quartal": t("ui.wizard.step7.ze_quartal"),
        "jahr": t("ui.wizard.step7.ze_jahr"),
    }
    ze_idx = ze_options.index(a.zeiteinheit) if a.zeiteinheit in ze_options else 0
    zeiteinheit = st.selectbox(
        t("ui.wizard.step7.zeiteinheit"), ze_options, index=ze_idx,
        format_func=lambda x: ze_labels[x], key=key("zeiteinheit"),
    )
    st.caption(t("ui.wizard.step7.zeiteinheit_help"))

    datumsfeld: str | None = None
    if zeiteinheit != "keine":
        datumsfeld = st.text_input(
            t("ui.wizard.step7.datumsfeld"), value=a.datumsfeld or "date", key=key("datumsfeld")
        )

    reihen = _external_series(a, paths, key)

    if st.button(submit_label, key=key("submit")):
        try:
            new_ausw = AuswertungConfig(
                zeiteinheit=zeiteinheit,
                datumsfeld=(datumsfeld or None) if zeiteinheit != "keine" else None,
                externe_reihen=[ExterneReiheConfig(**r) for r in reihen],
            )
        except ValueError as exc:
            st.error(str(exc))
            return None
        return config.model_copy(update={"auswertung": new_ausw})
    return None


def _external_series(a: AuswertungConfig, paths: ProjectPaths, key) -> list[dict]:
    st.subheader(t("ui.wizard.step7.extern_header"))
    st.caption(t("ui.wizard.step7.extern_note"))

    struct_key = key("extern")
    if struct_key not in st.session_state:
        st.session_state[struct_key] = [
            {"datei": r.datei, "name": r.name} for r in a.externe_reihen
        ]
    reihen = st.session_state[struct_key]

    uploaded = st.file_uploader(t("ui.wizard.step7.extern_upload"), key=key("extern_up"))
    name = st.text_input(t("ui.wizard.step7.extern_name"), value="", key=key("extern_name"))
    if st.button(t("ui.common.add"), key=key("extern_add")):
        if uploaded is not None and name.strip():
            paths.extern.mkdir(parents=True, exist_ok=True)
            (paths.extern / uploaded.name).write_bytes(uploaded.getvalue())
            reihen.append({"datei": f"daten/extern/{uploaded.name}", "name": name.strip()})
            st.rerun()

    remove_idx: int | None = None
    for i, r in enumerate(reihen):
        col_a, col_b = st.columns([4, 1])
        col_a.write(f"{r['name']} — {r['datei']}")
        if col_b.button(t("ui.common.remove"), key=key("extern_rm", i)):
            remove_idx = i
    if remove_idx is not None:
        reihen.pop(remove_idx)
        st.rerun()

    return list(reihen)


# --------------------------------------------------------------------------- #
# 7. Project
# --------------------------------------------------------------------------- #
def projekt_form(
    config: Config, *, submit_label: str, key_prefix: str = ""
) -> Config | None:
    key = _keyer(key_prefix, "proj")
    name = st.text_input(
        t("ui.wizard.step1.name"), value=config.projekt.name,
        help=t("ui.wizard.step1.name_help"), key=key("name"),
    )
    beschreibung = st.text_input(
        t("ui.wizard.step1.beschreibung"),
        value=config.projekt.beschreibung or "", key=key("besch"),
    )
    if st.button(submit_label, key=key("submit")):
        projekt = ProjektConfig(name=name, beschreibung=beschreibung or None)
        return config.model_copy(update={"projekt": projekt})
    return None
