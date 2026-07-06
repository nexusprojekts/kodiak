"""Tests for kodiak.reports (document + reliability HTML renderers).

A mini in-memory project (real ``Database`` with hand-inserted rows) drives the
document report; the reliability report is fed with directly constructed
``ReliabilityReport``/``ConfusionResult`` objects so every rendering branch
(3-decimal alphas, ``None`` -> "–", confusion numbers, P/R/F1, fn_hint box,
keine_human box, coder stats) is exercised deterministically. See
docs/dev/M3_CONTRACT.md §6 and §10.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from kodiak import i18n
from kodiak.config import (
    AuswertungConfig,
    Codebuch,
    Config,
    ExterneReiheConfig,
    ImportConfig,
    Kategorie,
    ModellConfig,
    ProjektConfig,
    PruefungConfig,
    RelevanzfilterConfig,
    Variable,
)
from kodiak.db import Database
from kodiak.reliability import (
    AlphaResult,
    ConfusionResult,
    ReliabilityReport,
    precision_recall_f1,
)
from kodiak.reports import (
    ReliabilityBlock,
    render_all_document_reports,
    render_document_report,
    render_methods_report,
    render_reliability_report,
    slugify,
)
from kodiak.segmenter import Segment

EN_DASH = "–"  # "–" used for undefined numbers


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #
def _codebuch() -> Codebuch:
    return Codebuch(
        variablen=[
            Variable(
                name="haltung",
                typ="ordinal",
                kategorien=[
                    Kategorie(wert=0, label="Contra"),
                    Kategorie(wert=1, label="Neutral"),
                    Kategorie(wert=2, label="Pro"),
                ],
            ),
            Variable(
                name="fokus",
                typ="nominal",
                kategorien=[
                    # custom colour -> "#123456"; no colour -> palette fallback
                    Kategorie(wert="wirtschaft", label="Wirtschaft", farbe="#123456"),
                    Kategorie(wert="soziales", label="Soziales"),
                ],
            ),
        ]
    )


def _config(sprache: str = "en", name: str = "TestProjekt") -> Config:
    return Config(sprache=sprache, projekt=ProjektConfig(name=name))


SEG0 = "Erstes Segment ueber Wirtschaft und Politik."
SEG1 = "Zweites <script>evil()</script> Segment."
SEP = "\n\n"
DOC_TEXT = SEG0 + SEP + SEG1


def _mini_project(tmp_path: Path):
    """Real DB with one document, two segments, an LLM + a human coder, codings."""
    db = Database(tmp_path / "projekt.db")
    db.init_schema()
    pv = db.get_or_create_prompt_version(
        hash="abcdef0123456789", template_text="T", codebook_yaml="Y"
    )
    llm = db.get_or_create_coder(type="llm", name="modell-alpha")
    human = db.get_or_create_coder(type="human", name="anna")
    run = db.create_run(coder_id=llm, prompt_version_id=pv)

    doc = db.insert_document(
        source_id="doc-eins", title="Ein Titel", date="2021-01-01", text=DOC_TEXT, meta={}
    )
    s0, s1 = db.insert_segments(
        doc,
        [
            Segment(position=0, char_start=0, char_end=len(SEG0), text=SEG0),
            Segment(
                position=1,
                char_start=len(SEG0) + len(SEP),
                char_end=len(SEG0) + len(SEP) + len(SEG1),
                text=SEG1,
            ),
        ],
    )

    def code(seg, coder, var, value, *, valid=True, quotes=None, rationale=None, error=None):
        db.insert_coding(
            segment_id=seg,
            coder_id=coder,
            run_id=run,
            prompt_version_id=pv,
            variable=var,
            value=value,
            quotes=quotes or [],
            rationale=rationale,
            raw_response="{}",
            valid=valid,
            error=error,
        )

    code(s0, llm, "haltung", "2", quotes=["Pro-Beleg"], rationale="weil pro")
    code(s0, llm, "fokus", "wirtschaft", quotes=["Wirtschaft"])
    code(s1, human, "haltung", "0", rationale="mensch-kommentar")
    code(s1, llm, "fokus", "invalidwert", valid=False, error="value not allowed")
    return db, pv, doc, (s0, s1), (llm, human)


def _alpha_report() -> ReliabilityReport:
    return ReliabilityReport(
        per_variable={
            "haltung": AlphaResult(
                variable="haltung",
                messniveau="ordinal",
                alpha=0.75,
                n_units=10,
                n_coders=3,
                percent_agreement=0.9,
                ci_low=0.6,
                ci_high=0.9,
            ),
            "fokus": AlphaResult(
                variable="fokus",
                messniveau="nominal",
                alpha=None,  # undefined -> "–"
                n_units=0,
                n_coders=1,
                percent_agreement=None,
                ci_low=None,
                ci_high=None,
            ),
        },
        pairwise={
            "haltung": {(1, 2): 0.812345},
            "fokus": {},
        },
        coder_names={1: "modell-alpha", 2: "modell-beta"},
        scope="reportable",
        coder_group="llm",
    )


def _confusion() -> ConfusionResult:
    matrix = [[5, 1, 0], [2, 3, 1], [0, 1, 4]]
    per_cat, acc = precision_recall_f1(matrix, ["0", "1", "2"])
    return ConfusionResult(
        variable="haltung",
        ref_label="Human",
        pred_coder_id=1,
        pred_coder_name="modell-alpha",
        categories=["0", "1", "2"],
        matrix=matrix,
        n_pairs=17,
        accuracy=acc,
        per_category=per_cat,
    )


# A representative false-negative estimate dict (raw floats/ints as produced by
# workflow.run_analyze); the report formats it (quote -> "10.0 %", CI -> 3 dec).
FN_SAMPLE = {
    "n_verworfen": 100,
    "n_stichprobe": 30,
    "n_bewertet": 30,
    "n_relevant_laut_mensch": 3,
    "fn_quote": 0.1,
    "ci_low": 0.034,
    "ci_high": 0.257,
    "n_codierer": 2,
}


def _reliability_html(
    tmp_path, *, confusion=True, fn_hint=False, fn_schaetzung=None, sprache="en"
) -> str:
    i18n.set_language(sprache)
    blocks = [
        ReliabilityBlock(
            titel="Human-LLM primary block", hinweis=None, report=_alpha_report()
        ),
        ReliabilityBlock(
            titel="Consistency block",
            hinweis="consistency disclaimer note",
            report=_alpha_report(),
        ),
    ]
    out = tmp_path / "ergebnisse" / "reliabilitaet.html"
    render_reliability_report(
        config=_config(sprache),
        codebuch=_codebuch(),
        blocks=blocks,
        confusion=[_confusion()] if confusion else [],
        coder_stats=[
            {"coder_id": 1, "name": "modell-alpha", "type": "llm", "n_valid": 9, "n_invalid": 1}
        ],
        n_segments=42,
        prompt_version_hash="abcdef0123456789",
        warnings=["a warning line"],
        fn_hint=fn_hint,
        fn_schaetzung=fn_schaetzung,
        out_path=out,
    )
    return out.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Document report
# --------------------------------------------------------------------------- #
def test_document_report_file_and_content(tmp_path):
    db, pv, doc, _segs, _coders = _mini_project(tmp_path)
    out_dir = tmp_path / "ergebnisse"
    path = render_document_report(
        db, _config(), _codebuch(), document_id=doc, prompt_version_id=pv, out_dir=out_dir
    )
    db.close()

    assert path.exists()
    assert path == out_dir / "reports" / f"{doc:04d}_doc-eins.html"
    html = path.read_text(encoding="utf-8")

    # Header + coder names with localized type suffix.
    assert "Ein Titel" in html
    assert "modell-alpha (LLM)" in html
    assert "anna (human)" in html

    # Select controls.
    assert '<select id="coder">' in html
    assert '<select id="variable">' in html

    # Custom farbe + palette fallback (legend colour chips).
    assert "#123456" in html            # custom farbe (legend swatch)
    assert "#F28E2B" in html            # palette fallback (fokus/soziales, index 1)
    # Segment background carries the alpha-appended custom colour.
    assert "#12345666" in html

    # Quotes highlighted in the per-segment details, invalid badge shown.
    assert "<mark>Pro-Beleg</mark>" in html
    assert i18n.t("report.invalid_badge") in html  # "invalid"
    assert "value not allowed" in html
    assert "mensch-kommentar" in html


def test_document_report_spaced_variable_name_highlight(tmp_path):
    """F09: a variable name containing a space must not break the highlight.

    The highlight is keyed on the variable's codebook index (attribute-safe),
    not its raw name, so ``data-k-<cid>-<index>`` stays a single well-formed
    attribute and the ``<option value>`` carries that same numeric index.
    """
    from html.parser import HTMLParser

    db = Database(tmp_path / "projekt.db")
    db.init_schema()
    pv = db.get_or_create_prompt_version(
        hash="abcdef0123456789", template_text="T", codebook_yaml="Y"
    )
    llm = db.get_or_create_coder(type="llm", name="modell-alpha")
    run = db.create_run(coder_id=llm, prompt_version_id=pv)
    text = "Ein Segment ueber Politik."
    doc = db.insert_document(source_id="doc", title="T", date=None, text=text, meta={})
    (seg,) = db.insert_segments(
        doc, [Segment(position=0, char_start=0, char_end=len(text), text=text)]
    )
    db.insert_coding(
        segment_id=seg, coder_id=llm, run_id=run, prompt_version_id=pv,
        variable="Policy Stance", value="pro", quotes=["Politik"], rationale=None,
        raw_response="{}", valid=True, error=None,
    )
    codebuch = Codebuch(
        variablen=[
            Variable(
                name="Policy Stance",
                typ="nominal",
                kategorien=[
                    Kategorie(wert="pro", label="Pro", farbe="#123456"),
                    Kategorie(wert="contra", label="Contra"),
                ],
            )
        ]
    )
    path = render_document_report(
        db, _config(), codebuch, document_id=doc, prompt_version_id=pv,
        out_dir=tmp_path / "ergebnisse",
    )
    db.close()
    html = path.read_text(encoding="utf-8")

    class _Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.seg_attr_names: list[str] = []
            self._in_var_select = False
            self.option_values: list[str | None] = []

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            if tag == "span" and d.get("id") == "seg-0":
                self.seg_attr_names = [name for name, _ in attrs]
            if tag == "select" and d.get("id") == "variable":
                self._in_var_select = True
            if tag == "option" and self._in_var_select:
                self.option_values.append(d.get("value"))

        def handle_endtag(self, tag):
            if tag == "select":
                self._in_var_select = False

    parser = _Parser()
    parser.feed(html)

    data_attrs = [a for a in parser.seg_attr_names if a.startswith("data-k-")]
    assert len(data_attrs) == 1, parser.seg_attr_names
    attr = data_attrs[0]
    assert re.fullmatch(r"data-k-\d+-\d+", attr), attr
    # No split leftover (e.g. a stray "stance" attribute from the space).
    assert "stance" not in parser.seg_attr_names
    var_index = attr.rsplit("-", 1)[1]
    assert var_index in parser.option_values
    # The custom colour still reaches the span attribute value.
    assert "#12345666" in html


def test_document_report_escapes_untrusted_segment_text(tmp_path):
    db, pv, doc, _segs, _coders = _mini_project(tmp_path)
    path = render_document_report(
        db, _config(), _codebuch(), document_id=doc, prompt_version_id=pv,
        out_dir=tmp_path / "ergebnisse",
    )
    db.close()
    html = path.read_text(encoding="utf-8")
    # The segment's <script> must appear escaped, never as a live tag.
    assert "&lt;script&gt;evil()&lt;/script&gt;" in html
    assert "<script>evil()" not in html


def test_document_report_gap_and_full_text_present(tmp_path):
    db, pv, doc, _segs, _coders = _mini_project(tmp_path)
    path = render_document_report(
        db, _config(), _codebuch(), document_id=doc, prompt_version_id=pv,
        out_dir=tmp_path / "ergebnisse",
    )
    db.close()
    html = path.read_text(encoding="utf-8")
    # Both segments wrapped in spans (anchors) and the plain first segment text present.
    assert 'id="seg-0"' in html
    assert 'id="seg-1"' in html
    assert "Erstes Segment ueber Wirtschaft" in html


def test_document_report_self_contained(tmp_path):
    db, pv, doc, _segs, _coders = _mini_project(tmp_path)
    path = render_document_report(
        db, _config(), _codebuch(), document_id=doc, prompt_version_id=pv,
        out_dir=tmp_path / "ergebnisse",
    )
    db.close()
    html = path.read_text(encoding="utf-8")
    assert "http://" not in html
    assert "https://" not in html


def test_render_all_document_reports(tmp_path):
    db, pv, _doc, _segs, _coders = _mini_project(tmp_path)
    # A second document WITHOUT codings must be skipped.
    db.insert_document(source_id="doc-zwei", title="Leer", date=None, text="x", meta={})
    paths = render_all_document_reports(
        db, _config(), _codebuch(), prompt_version_id=pv, out_dir=tmp_path / "ergebnisse"
    )
    db.close()
    assert len(paths) == 1
    assert all(p.exists() for p in paths)
    assert paths[0].name.endswith("doc-eins.html")


def test_document_report_ohne_datum(tmp_path):
    db = Database(tmp_path / "projekt.db")
    db.init_schema()
    pv = db.get_or_create_prompt_version(hash="hh", template_text="T", codebook_yaml="Y")
    llm = db.get_or_create_coder(type="llm", name="m")
    run = db.create_run(coder_id=llm, prompt_version_id=pv)
    doc = db.insert_document(source_id="d", title=None, date=None, text="hallo welt", meta={})
    (s0,) = db.insert_segments(doc, [Segment(position=0, char_start=0, char_end=5, text="hallo")])
    db.insert_coding(
        segment_id=s0, coder_id=llm, run_id=run, prompt_version_id=pv, variable="haltung",
        value="1", quotes=[], rationale=None, raw_response="{}", valid=True, error=None,
    )
    path = render_document_report(
        db, _config(), _codebuch(), document_id=doc, prompt_version_id=pv,
        out_dir=tmp_path / "ergebnisse",
    )
    db.close()
    html = path.read_text(encoding="utf-8")
    assert i18n.t("report.ohne_datum") in html  # "no date"


# --------------------------------------------------------------------------- #
# Reliability report
# --------------------------------------------------------------------------- #
def test_reliability_block_titles_and_note(tmp_path):
    html = _reliability_html(tmp_path)
    assert "Human-LLM primary block" in html
    assert "Consistency block" in html
    assert "consistency disclaimer note" in html


def test_reliability_alpha_three_decimals_and_dash(tmp_path):
    html = _reliability_html(tmp_path)
    assert "0.750" in html                 # alpha 0.75 -> 3 decimals
    assert "0.900" in html                 # percent agreement 0.9
    assert "[0.600, 0.900]" in html        # CI 3 decimals
    assert EN_DASH in html                 # None alpha/CI/percent -> "–"


def test_reliability_pairwise_two_decimals(tmp_path):
    html = _reliability_html(tmp_path)
    assert i18n.t("report.paarmatrix") in html
    assert "0.81" in html                  # 0.812345 -> 2 decimals
    assert "modell-beta" in html           # coder name label


def test_reliability_confusion_numbers_and_prf(tmp_path):
    html = _reliability_html(tmp_path, confusion=True)
    assert i18n.t("report.konfusion_titel") in html
    # Category labels appear on the confusion axes.
    assert "Contra" in html
    assert "Neutral" in html
    assert "Pro" in html
    # Accuracy 12/17 -> 0.706, P/R for category "0".
    assert "0.706" in html
    assert "0.714" in html                 # precision 5/7
    assert "0.833" in html                 # recall 5/6
    # ref_label + pred coder name are the matrix axes headers.
    assert "Human" in html
    assert "modell-alpha" in html


def test_reliability_keine_human_box_when_no_confusion(tmp_path):
    html = _reliability_html(tmp_path, confusion=False)
    assert "No human codings yet" in html  # report.keine_human (EN)
    assert i18n.t("report.konfusion_intro") not in html


def test_reliability_fn_hint_toggle(tmp_path):
    with_hint = _reliability_html(tmp_path / "a", fn_hint=True)
    without = _reliability_html(tmp_path / "b", fn_hint=False)
    assert "false-negative estimate" in with_hint
    assert "false-negative estimate" not in without


def test_reliability_fn_schaetzung_replaces_red_hint(tmp_path):
    # Estimate present -> neutral validation box with numbers, no red hint box
    # (even though fn_hint is also True). AC #12.
    html = _reliability_html(tmp_path, fn_hint=True, fn_schaetzung=FN_SAMPLE)
    assert i18n.t("report.fn_titel") in html          # "Relevance-filter validation"
    assert "10.0 %" in html                            # 0.1 quote -> percentage
    assert "0.034" in html and "0.257" in html         # Wilson CI bounds, 3 decimals
    # The red hint's distinctive wording must be gone.
    assert "unmonitored blind spot" not in html
    assert '<div class="box info">' in html


def test_reliability_red_hint_without_estimate(tmp_path):
    # Only fn_hint (no estimate) -> the red hint box, not the validation box.
    html = _reliability_html(tmp_path, fn_hint=True, fn_schaetzung=None)
    assert "unmonitored blind spot" in html            # report.fn_hinweis (EN)
    assert '<div class="box hint">' in html
    assert i18n.t("report.fn_titel") not in html


def test_reliability_coder_stats_invalid_share(tmp_path):
    html = _reliability_html(tmp_path)
    assert i18n.t("report.invalid_titel") in html
    assert "modell-alpha" in html
    assert "10.0 %" in html                # 1 invalid of 10 -> 10.0 %


def test_reliability_warnings_box(tmp_path):
    html = _reliability_html(tmp_path)
    assert i18n.t("report.warnungen") in html
    assert "a warning line" in html


def test_reliability_self_contained(tmp_path):
    html = _reliability_html(tmp_path)
    assert "http://" not in html
    assert "https://" not in html


# --------------------------------------------------------------------------- #
# Language switch (report language = config.sprache, applied by the caller)
# --------------------------------------------------------------------------- #
def test_reliability_language_de_vs_en(tmp_path):
    de = _reliability_html(tmp_path / "de", sprache="de")
    assert "Reliabilitätsbericht" in de
    assert "Reliability report" not in de

    i18n.set_language("en")
    en = _reliability_html(tmp_path / "en", sprache="en")
    assert "Reliability report" in en
    assert "Reliabilitätsbericht" not in en


def test_document_language_de(tmp_path):
    db, pv, doc, _segs, _coders = _mini_project(tmp_path)
    i18n.set_language("de")
    path = render_document_report(
        db, _config("de"), _codebuch(), document_id=doc, prompt_version_id=pv,
        out_dir=tmp_path / "ergebnisse",
    )
    db.close()
    html = path.read_text(encoding="utf-8")
    assert i18n.t("report.codierungen_titel") in html  # "Codierungen pro Segment"
    assert "anna (Mensch)" in html                     # DE human type label


# --------------------------------------------------------------------------- #
# Methods report (Markdown)
# --------------------------------------------------------------------------- #
# A false-negative estimate over an 8-segment discarded sample: 1/8 judged
# relevant -> 12.5 %, with a hand-picked Wilson-style CI.
FN_METHODS = {
    "n_verworfen": 8,
    "n_stichprobe": 8,
    "n_bewertet": 8,
    "n_relevant_laut_mensch": 1,
    "fn_quote": 0.125,
    "ci_low": 0.022,
    "ci_high": 0.473,
    "n_codierer": 2,
}

# Random sample 3 of 12 relevant (coded population) -> 25.0 %; all 8 discarded
# segments judged -> 100.0 %.
SAMPLE_METHODS = {"n_zufall": 3, "n_dissens": 2, "n_gefiltert": 8}


def _methods_summary(pv_id: int) -> dict:
    """A reliabilitaet.json-shaped dict with all three blocks (human primary)."""

    def _block(scope, group, seg, n, alpha, ci_low, ci_high, pa):
        return {
            "scope": scope,
            "coder_group": group,
            "segment_set": seg,
            "n_segmente": n,
            "coder_names": {"1": "modell-alpha", "2": "modell-beta"},
            "variablen": {
                "haltung": {
                    "messniveau": "ordinal",
                    "alpha": alpha,
                    "n_units": n,
                    "n_coders": 2,
                    "percent_agreement": pa,
                    "ci_low": ci_low,
                    "ci_high": ci_high,
                }
            },
        }

    return {
        "prompt_version_id": pv_id,
        "reportable_llm": _block(
            "reportable", "llm", "zufallsstichprobe", 3, 0.75, 0.6, 0.9, 0.9
        ),
        "diagnostic_llm": {
            "scope": "diagnostic",
            "coder_group": "llm",
            "segment_set": "zufall_und_dissens",
            "n_segmente": 5,
            "coder_names": {},
            # undefined alpha -> "–" in the table
            "variablen": {
                "haltung": {
                    "messniveau": "ordinal",
                    "alpha": None,
                    "n_units": 0,
                    "n_coders": 1,
                    "percent_agreement": None,
                    "ci_low": None,
                    "ci_high": None,
                }
            },
        },
        "reportable_human_vs_llm": _block(
            "reportable", "human_vs_llm", "zufallsstichprobe", 3, 0.66, 0.5, 0.8, 0.85
        ),
        "filter_validierung": {"aktiv": True, "schaetzung": dict(FN_METHODS)},
    }


def _methods_project(tmp_path: Path):
    """Real DB (1 doc, 20 segments: 12 relevant / 8 discarded), 2 prompt versions,
    an Ollama LLM coder (seed + digest in params) with a finished run and codings."""
    db = Database(tmp_path / "projekt.db")
    db.init_schema()
    pv1 = db.get_or_create_prompt_version(
        hash="aaaabbbbcccc1111", template_text="T1", codebook_yaml="Y"
    )
    pv2 = db.get_or_create_prompt_version(
        hash="ddddeeeeffff2222", template_text="T2", codebook_yaml="Y"
    )
    llm = db.get_or_create_coder(
        type="llm",
        name="modell-alpha",
        provider="ollama",
        model="llama3",
        params={
            "temperature": 0.0,
            "seed": 42,
            "ollama_digest": "sha256:deadbeef01",
            "ollama_quantisierung": "Q4_K_M",
        },
    )
    db.get_or_create_coder(type="human", name="anna")
    run = db.create_run(coder_id=llm, prompt_version_id=pv2)
    db.finish_run(run, status="fertig", stats={})

    doc = db.insert_document(
        source_id="d1", title="T", date="2021-01-01", text="x" * 400, meta={}
    )
    segs = db.insert_segments(
        doc,
        [Segment(position=i, char_start=i, char_end=i + 1, text="x") for i in range(20)],
    )
    for i, sid in enumerate(segs):
        db.set_relevance(segment_id=sid, relevant=(i < 12), source="schlagwort")
    # One coding under pv2 so coding_stats_by_coder returns the LLM coder.
    db.insert_coding(
        segment_id=segs[0], coder_id=llm, run_id=run, prompt_version_id=pv2,
        variable="haltung", value="2", quotes=[], rationale=None,
        raw_response="{}", valid=True, error=None,
    )
    return db, pv2


def _methods_config(sprache: str = "en", *, filter_aktiv: bool = True) -> Config:
    return Config(
        sprache=sprache,
        projekt=ProjektConfig(name="TestProjekt"),
        **{
            "import": ImportConfig(
                importer="bundestag_opendata",
                params={"wahlperioden": [20, 21], "fraktion": "Fraktion A"},
            )
        },
        modelle=[
            ModellConfig(
                name="modell-alpha",
                provider="ollama",
                modell_id="llama3",
                base_url="http://localhost:11434/v1",
                seed=42,
            )
        ],
        relevanzfilter=RelevanzfilterConfig(
            aktiv=filter_aktiv,
            methode="beides",
            schlagwoerter=["klima", "energie"],
            modell="modell-alpha",
        ),
        pruefung=PruefungConfig(
            stichprobe_prozent=10.0, stichprobe_min_n=5, gefiltert_min_n=8
        ),
        auswertung=AuswertungConfig(
            zeiteinheit="monat",
            externe_reihen=[ExterneReiheConfig(datei="ext.csv", name="Umfragewerte")],
        ),
    )


def test_methods_report_en_full(tmp_path):
    db, pv = _methods_project(tmp_path)
    i18n.set_language("en")
    path = render_methods_report(
        db,
        _methods_config("en"),
        _codebuch(),
        prompt_version_id=pv,
        analyze_summary=_methods_summary(pv),
        sample_info=SAMPLE_METHODS,
        fn_schaetzung=dict(FN_METHODS),
        zeitreihe_pfad=tmp_path / "zeitreihe.csv",
        out_dir=tmp_path,
    )
    db.close()
    assert path == tmp_path / "methodenbericht.md"
    md = path.read_text(encoding="utf-8")

    # Title + every section heading present (via the §9 keys).
    for key in (
        "report.methode.titel",
        "report.methode.h_daten",
        "report.methode.h_filter",
        "report.methode.h_modelle",
        "report.methode.h_prompts",
        "report.methode.h_codierung",
        "report.methode.h_stichprobe",
        "report.methode.h_reliabilitaet",
        "report.methode.h_invalid",
        "report.methode.h_zeitreihe",
        "report.methode.h_datenschutz",
        "report.methode.h_repro",
        "report.methode.h_limitationen",
    ):
        assert i18n.t(key) in md

    # Reproducibility: the seed value and the Ollama digest surface.
    assert "seed=42" in md
    assert "sha256:deadbeef01" in md
    assert "Q4_K_M" in md

    # False-negative figures (formatted).
    assert "12.5 %" in md            # 0.125 quote
    assert "0.022" in md and "0.473" in md  # CI bounds
    assert i18n.t("report.fn_titel") in md

    # Prompt versions: short (12-char) hashes + the active marker.
    assert "ddddeeeeffff" in md
    assert "aaaabbbbcccc" in md
    assert i18n.t("report.methode.prompt_aktiv") in md

    # Sampling probabilities.
    assert "25.0 %" in md            # 3 of 12 relevant
    assert "100.0 %" in md           # 8 of 8 discarded

    # The mandatory reliability framing paragraph.
    assert i18n.t("report.methode.rel_hinweis") in md

    # All five limitation bullets.
    for i in range(1, 6):
        assert i18n.t(f"report.methode.lim_{i}") in md

    # Data-protection provider list entry.
    assert "modell-alpha (ollama, http://localhost:11434/v1)" in md

    # Active filter block content: keywords + confirmation model.
    assert "klima, energie" in md
    assert i18n.t("report.methode.filter_inaktiv") not in md


def test_methods_report_de(tmp_path):
    db, pv = _methods_project(tmp_path)
    i18n.set_language("de")
    path = render_methods_report(
        db,
        _methods_config("de"),
        _codebuch(),
        prompt_version_id=pv,
        analyze_summary=_methods_summary(pv),
        sample_info=SAMPLE_METHODS,
        fn_schaetzung=dict(FN_METHODS),
        zeitreihe_pfad=tmp_path / "zeitreihe.csv",
        out_dir=tmp_path,
    )
    db.close()
    md = path.read_text(encoding="utf-8")
    assert "# Methodenbericht" in md
    assert "Methods report" not in md
    assert i18n.t("report.methode.rel_hinweis") in md   # DE framing text
    assert "Mensch×LLM" in md
    # Numbers are language-independent.
    assert "seed=42" in md and "sha256:deadbeef01" in md
    assert "12.5 %" in md
    assert i18n.t("report.methode.prompt_aktiv") in md  # "aktiv"


def test_methods_report_sample_fehlt(tmp_path):
    db, pv = _methods_project(tmp_path)
    i18n.set_language("en")
    path = render_methods_report(
        db,
        _methods_config("en"),
        _codebuch(),
        prompt_version_id=pv,
        analyze_summary=_methods_summary(pv),
        sample_info=None,
        fn_schaetzung=dict(FN_METHODS),
        zeitreihe_pfad=tmp_path / "zeitreihe.csv",
        out_dir=tmp_path,
    )
    db.close()
    md = path.read_text(encoding="utf-8")
    assert i18n.t("report.methode.stichprobe_fehlt") in md
    # The design line's leading phrase must be absent.
    assert "Stratified random sample" not in md


def test_methods_report_filter_inactive_no_fn_box(tmp_path):
    db, pv = _methods_project(tmp_path)
    i18n.set_language("en")
    path = render_methods_report(
        db,
        _methods_config("en", filter_aktiv=False),
        _codebuch(),
        prompt_version_id=pv,
        analyze_summary=_methods_summary(pv),
        sample_info=SAMPLE_METHODS,
        fn_schaetzung=None,
        zeitreihe_pfad=None,
        out_dir=tmp_path,
    )
    db.close()
    md = path.read_text(encoding="utf-8")
    assert i18n.t("report.methode.filter_inaktiv") in md
    # No false-negative box of either kind when the filter is off.
    assert i18n.t("report.fn_titel") not in md
    assert "unmonitored blind spot" not in md  # report.fn_hinweis


def test_methods_report_no_timeseries(tmp_path):
    db, pv = _methods_project(tmp_path)
    i18n.set_language("en")
    path = render_methods_report(
        db,
        _methods_config("en"),
        _codebuch(),
        prompt_version_id=pv,
        analyze_summary=_methods_summary(pv),
        sample_info=SAMPLE_METHODS,
        fn_schaetzung=dict(FN_METHODS),
        zeitreihe_pfad=None,
        out_dir=tmp_path,
    )
    db.close()
    md = path.read_text(encoding="utf-8")
    assert i18n.t("report.methode.zeitreihe_keine") in md


# --------------------------------------------------------------------------- #
# Prompt-stability section (M5, plan §8.9) — reliability HTML + methods report
# --------------------------------------------------------------------------- #
def _stab_payload() -> dict:
    """A ``stabilitaet.json``-shaped payload (one alpha=1.0, one undefined)."""
    return {
        "seed": 12345,
        "n_segmente": 6,
        "n_paraphrasen": 5,
        "varianten": [{"label": f"v{i}"} for i in range(6)],
        "modelle": {
            "modell-alpha": {
                "haltung": {
                    "alpha": 1.0,
                    "n_units": 6,
                    "n_varianten": 6,
                    "messniveau": "ordinal",
                },
                "fokus": {
                    "alpha": None,
                    "n_units": 6,
                    "n_varianten": 6,
                    "messniveau": "nominal",
                },
            }
        },
    }


def test_reliability_stability_section(tmp_path):
    i18n.set_language("en")
    out = tmp_path / "ergebnisse" / "reliabilitaet.html"
    render_reliability_report(
        config=_config(),
        codebuch=_codebuch(),
        blocks=[ReliabilityBlock(titel="B", hinweis=None, report=_alpha_report())],
        confusion=[],
        coder_stats=[
            {"coder_id": 1, "name": "modell-alpha", "type": "llm",
             "n_valid": 9, "n_invalid": 1}
        ],
        n_segments=6,
        prompt_version_hash="deadbeefcafef00d",
        warnings=[],
        fn_hint=False,
        fn_schaetzung=None,
        prompt_stabilitaet=_stab_payload(),
        out_path=out,
    )
    html = out.read_text(encoding="utf-8")
    assert i18n.t("report.stab.titel") in html
    # The disclaimer note renders (autoescape mangles ' and &, so match a safe
    # substring); it must frame the section as diagnostic inter-prompt reliability.
    assert "inter-prompt reliability" in html
    assert "Diagnostic only" in html
    # Meta line (6 variants = original + 5 paraphrases, 6 segments, seed 12345).
    assert i18n.t("report.stab.meta", v=6, p=5, n=6, seed=12345) in html
    # Column headers + values: alpha 1.000 and the en-dash for the undefined one.
    assert i18n.t("report.stab.spalte_alpha") in html
    assert "1.000" in html
    assert EN_DASH in html


def test_reliability_no_stability_section_when_absent(tmp_path):
    # The shared helper never passes prompt_stabilitaet -> default None -> no section.
    html = _reliability_html(tmp_path)
    assert i18n.t("report.stab.titel") not in html


def test_methods_report_stability_section(tmp_path):
    db, pv = _methods_project(tmp_path)
    i18n.set_language("en")
    summary = _methods_summary(pv)
    summary["prompt_stabilitaet"] = _stab_payload()
    path = render_methods_report(
        db,
        _methods_config("en"),
        _codebuch(),
        prompt_version_id=pv,
        analyze_summary=summary,
        sample_info=SAMPLE_METHODS,
        fn_schaetzung=dict(FN_METHODS),
        zeitreihe_pfad=None,
        out_dir=tmp_path,
    )
    db.close()
    md = path.read_text(encoding="utf-8")
    assert i18n.t("mb.stab.titel") in md
    assert i18n.t("mb.stab.text", p=5, n=6) in md
    # Table headers reused from the report.stab.* group + alpha value.
    assert i18n.t("report.stab.spalte_varianten") in md
    assert "1.000" in md


def test_methods_report_no_stability_when_absent(tmp_path):
    db, pv = _methods_project(tmp_path)
    i18n.set_language("en")
    path = render_methods_report(
        db,
        _methods_config("en"),
        _codebuch(),
        prompt_version_id=pv,
        analyze_summary=_methods_summary(pv),  # no prompt_stabilitaet key
        sample_info=SAMPLE_METHODS,
        fn_schaetzung=dict(FN_METHODS),
        zeitreihe_pfad=None,
        out_dir=tmp_path,
    )
    db.close()
    md = path.read_text(encoding="utf-8")
    assert i18n.t("mb.stab.titel") not in md


# --------------------------------------------------------------------------- #
# slugify
# --------------------------------------------------------------------------- #
def test_slugify_cases():
    assert slugify("hello world") == "hello-world"
    assert slugify("doc-eins") == "doc-eins"
    assert slugify("") == "dokument"
    assert slugify("!!!") == "dokument"
    assert slugify("Über---Test  ") == "ber-test"
    # Umlauts / non-ascii collapse to hyphens, result stays slug-safe.
    out = slugify("Bären Straße")
    assert re.fullmatch(r"[a-z0-9_-]+", out)
    assert " " not in out and "ä" not in out
    # Overlong is truncated.
    assert len(slugify("x" * 200)) <= 60
