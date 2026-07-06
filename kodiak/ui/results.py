"""Results page: run the analysis and download the reports/exports
(M3_CONTRACT §7.6).

Generating and browsing reports reveals LLM labels (model names, category
assignments), so the page arms the blindness flag on every render — the
blind-coding page turns that flag into a warning. The heavy lifting is
``workflow.run_analyze`` (shared with the CLI and the dashboard); this page only
drives it and lists the resulting files with per-file download buttons.
"""

from __future__ import annotations

import streamlit as st

from kodiak import workflow
from kodiak.config import KodiakError, ProjectPaths
from kodiak.i18n import t
from kodiak.ui import state

# Files listed (in this order) when present; document reports are appended.
_TOP_LEVEL_FILES = (
    "reliabilitaet.html",
    "reliabilitaet.json",
    "datensatz.csv",
    "datensatz_wide.csv",
    "pruefliste.csv",
)

# M4 outputs with dedicated download labels, listed after the generic files when
# present (time aggregation is optional; the methods report needs html_reports).
_SPECIAL_FILES = (
    ("zeitreihe.csv", "ui.results.zeitreihe"),
    ("methodenbericht.md", "ui.results.methodenbericht"),
)


# --------------------------------------------------------------------------- #
# Page entry
# --------------------------------------------------------------------------- #
def render(paths: ProjectPaths) -> None:
    """Render the results page for the open project."""
    st.title(t("ui.pages.results"))
    # This page exposes model labels — arm the blindness warning unconditionally.
    state.mark_labels_seen()

    st.info(t("ui.results.intro"))

    config, config_err = state.load_config_safe(paths)
    codebuch, codebuch_err = state.load_codebuch_safe(paths)
    _generate_section(paths, config, config_err, codebuch, codebuch_err)
    _file_list(paths)


# --------------------------------------------------------------------------- #
# Generate reports
# --------------------------------------------------------------------------- #
def _generate_section(paths, config, config_err, codebuch, codebuch_err) -> None:
    """Offer the generate button and run ``workflow.run_analyze`` on click."""
    if config is None:
        st.error(config_err or "")
        return
    if codebuch is None:
        st.error(codebuch_err or "")
        return

    if not st.button(t("ui.results.generieren"), key="results_generate"):
        return

    codebuch_raw = paths.codebuch_yaml.read_text(encoding="utf-8")
    db = state.get_db(paths)
    try:
        with st.spinner():
            result = workflow.run_analyze(
                db,
                config,
                codebuch,
                codebuch_raw=codebuch_raw,
                ergebnisse=paths.ergebnisse,
                html_reports=True,
                project_dir=paths.root,
            )
    except KodiakError as exc:
        st.error(str(exc))
        return

    for warning in result.warnings:
        st.warning(warning)
    st.success(t("ui.results.erzeugt", dir=str(paths.ergebnisse)))


# --------------------------------------------------------------------------- #
# File list with download buttons
# --------------------------------------------------------------------------- #
def _file_list(paths: ProjectPaths) -> None:
    """List the generated result files with size + a per-file download button."""
    st.subheader(t("ui.results.dateien"))

    files = [
        paths.ergebnisse / name
        for name in _TOP_LEVEL_FILES
        if (paths.ergebnisse / name).exists()
    ]
    reports_dir = paths.ergebnisse / "reports"
    if reports_dir.is_dir():
        files.extend(sorted(reports_dir.glob("*.html")))

    specials = [
        (paths.ergebnisse / name, label_key)
        for name, label_key in _SPECIAL_FILES
        if (paths.ergebnisse / name).exists()
    ]

    if not files and not specials:
        st.info(t("ui.results.leer"))
        st.caption(str(paths.ergebnisse))
        return

    for i, file in enumerate(files):
        name_col, size_col, dl_col = st.columns([3, 1, 1])
        name_col.write(file.name)
        size_col.write(_human_size(file.stat().st_size))
        dl_col.download_button(
            t("ui.results.download"),
            file.read_bytes(),
            file_name=file.name,
            key=f"results_dl_{i}",
        )

    # M4: time series (CSV) and methods report (Markdown) with dedicated labels.
    for i, (file, label_key) in enumerate(specials):
        name_col, size_col, dl_col = st.columns([3, 1, 1])
        name_col.write(file.name)
        size_col.write(_human_size(file.stat().st_size))
        dl_col.download_button(
            t(label_key),
            file.read_bytes(),
            file_name=file.name,
            key=f"results_special_dl_{i}",
        )
    st.caption(str(paths.ergebnisse))


def _human_size(n: int) -> str:
    """Human-readable byte size (B/KB/MB/GB, one decimal above bytes)."""
    size = float(n)
    for unit in ("B", "KB", "MB"):
        if size < 1024.0:
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GB"
