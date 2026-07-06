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
from kodiak.config import Codebuch, Config, Kategorie, ProjektConfig, Variable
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


def _reliability_html(tmp_path, *, confusion=True, fn_hint=False, sprache="en") -> str:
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
