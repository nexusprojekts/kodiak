"""End-to-end (DoD) integration test for the M1 pipeline with the mock LLM.

Drives ``kodiak.cli.main`` over a scratch project whose corpus is the shipped
``examples/beispiel_daten.csv`` and whose codebook is a copy of
``examples/beispiel_codebuch.yaml``, using two ``mock`` coders so an
inter-coder Krippendorff's alpha is defined. Verifies:

* import -> 20 documents, segment -> 20 segments, code -> 80 codings all valid,
* idempotent resume (second ``code`` adds no rows),
* hard-stop resume (a deleted subset is refilled exactly, no duplicates),
* every quote in ``datensatz.csv`` is a literal substring of its segment,
* ``analyze`` writes the datasets and yields a finite alpha per variable in
  ``[-1, 1]``.

See docs/dev/M1_CONTRACT.md §3 (``test_integration.py``).
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pandas as pd
import yaml

from kodiak import cli, i18n, workflow
from kodiak.coding import quote_in_segment
from kodiak.config import load_codebuch, project_paths, read_codebuch_raw
from kodiak.db import Database
from kodiak.i18n import t
from kodiak.prompts import prompt_version_hash, render_template_text
from kodiak.reliability import reliability_report

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


# --------------------------------------------------------------------------- #
# Regression fixtures for the review/analyze findings (F2/F3/F5/F8/F9/F10/F14)
# --------------------------------------------------------------------------- #
class _Seg:
    """Duck-typed :class:`~kodiak.segmenter.Segment` for direct DB insertion."""

    def __init__(self, text: str):
        self.position = 0
        self.char_start = 0
        self.char_end = len(text)
        self.text = text


_REVIEW_CODEBUCH = """\
kontext: probe
variablen:
  - name: haltung
    typ: ordinal
    kategorien:
      - {wert: 0, label: neg}
      - {wert: 1, label: mid}
      - {wert: 2, label: pos}
  - name: fokus
    typ: nominal
    kategorien: [a, b, c]
"""


def _build_review_project(
    tmp_path: Path,
    *,
    n_segments: int = 10,
    dissent_from: int = 8,
    stichprobe_prozent: float = 30.0,
    dissens: bool = True,
) -> tuple[Path, list[int], int]:
    """Build a scratch project with two LLM coders already coded directly in DB.

    Coders agree on segments ``[0, dissent_from)`` and disagree afterwards, so a
    dissent set exists. The prompt version is created with the REAL hash of the
    written codebook so ``cmd_analyze``/``_import_pruefliste`` resolve it as the
    active-codebook pv (no spurious F14 fallback warning). Returns
    ``(root, segment_ids, prompt_version_id)``.
    """
    root = tmp_path / "projekt"
    (root / "ergebnisse").mkdir(parents=True, exist_ok=True)

    config = {
        "projekt": {"name": "review-test"},
        "import": {
            "importer": "generic_csv",
            "params": {"datei": "none.csv", "spalten": {"id": "id", "text": "text"}},
        },
        "modelle": [
            {"name": "model-a", "provider": "mock"},
            {"name": "model-b", "provider": "mock"},
        ],
        "pruefung": {
            "stichprobe_prozent": stichprobe_prozent,
            "dissens_faelle_einschliessen": dissens,
        },
    }
    (root / "config.yaml").write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (root / "codebuch.yaml").write_text(_REVIEW_CODEBUCH, encoding="utf-8")

    db = Database(root / "projekt.db")
    db.init_schema()
    seg_ids: list[int] = []
    for i in range(n_segments):
        doc_id = db.insert_document(
            source_id=f"doc{i}", title=None, date=None, text=f"text {i}", meta={}
        )
        seg_ids.extend(db.insert_segments(doc_id, [_Seg(f"text {i}")]))

    template = render_template_text()
    raw = read_codebuch_raw(root / "codebuch.yaml")
    pv = db.get_or_create_prompt_version(
        hash=prompt_version_hash(template, raw),
        template_text=template,
        codebook_yaml=raw,
    )
    ca = db.get_or_create_coder(type="llm", name="model-a")
    cb = db.get_or_create_coder(type="llm", name="model-b")
    ra = db.create_run(coder_id=ca, prompt_version_id=pv)
    rb = db.create_run(coder_id=cb, prompt_version_id=pv)
    for idx, sid in enumerate(seg_ids):
        dis = idx >= dissent_from
        for coder, run in ((ca, ra), (cb, rb)):
            h = "1" if not dis else ("0" if coder == ca else "2")
            f = "a" if not dis else ("b" if coder == ca else "c")
            for var, val in (("haltung", h), ("fokus", f)):
                db.insert_coding(
                    segment_id=sid,
                    coder_id=coder,
                    run_id=run,
                    prompt_version_id=pv,
                    variable=var,
                    value=val,
                    quotes=[],
                    rationale=None,
                    raw_response="",
                    valid=True,
                    error=None,
                    repeat_index=0,
                )
    db.finish_run(ra, status="ok", stats={})
    db.finish_run(rb, status="ok", stats={})
    db.close()
    return root, seg_ids, pv


def _load_rel(root: Path) -> dict:
    """Read the reliabilitaet.json summary written by ``analyze``."""
    return json.loads(
        (root / "ergebnisse" / "reliabilitaet.json").read_text(encoding="utf-8")
    )


def _build_project(tmp_path: Path) -> Path:
    """Create a scratch project (two mock coders) and return its root dir."""
    root = tmp_path / "projekt"
    (root / "ergebnisse").mkdir(parents=True, exist_ok=True)

    config = {
        "projekt": {"name": "integration-test"},
        "import": {
            "importer": "generic_csv",
            "params": {
                "datei": str((EXAMPLES / "beispiel_daten.csv").resolve()),
                "spalten": {
                    "id": "id",
                    "text": "text",
                    "datum": "datum",
                    "meta": ["quelle"],
                },
            },
        },
        "segmentierung": {"strategie": "ganzer_text"},
        "modelle": [
            {"name": "mock-a", "provider": "mock"},
            {"name": "mock-b", "provider": "mock"},
        ],
        "codierung": {"wiederholungen": 1},
        "auswertung": {"zeiteinheit": "keine"},
    }
    (root / "config.yaml").write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    (root / "codebuch.yaml").write_text(
        (EXAMPLES / "beispiel_codebuch.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return root


def _count_codings(db_path: Path) -> int:
    db = Database(db_path)
    try:
        return sum(1 for _ in db.iter_codings())
    finally:
        db.close()


def test_full_pipeline_with_mock(tmp_path):
    root = _build_project(tmp_path)
    proj = ["--projekt", str(root)]
    db_path = root / "projekt.db"

    # --- import -> 20 documents --------------------------------------------
    assert cli.main(["import", *proj]) == 0
    db = Database(db_path)
    try:
        assert db.count_documents() == 20
    finally:
        db.close()

    # --- segment -> 20 segments (ganzer_text) ------------------------------
    assert cli.main(["segment", *proj]) == 0
    db = Database(db_path)
    try:
        assert db.count_segments() == 20
    finally:
        db.close()

    # --- code --mock -> 20 segments x 2 coders x 2 variables = 80 codings ---
    assert cli.main(["code", "--mock", *proj]) == 0
    db = Database(db_path)
    try:
        codings = list(db.iter_codings())
        assert len(codings) == 80
        assert all(int(c["valid"]) == 1 for c in codings)
    finally:
        db.close()

    # --- idempotent resume: second run adds no rows ------------------------
    assert cli.main(["code", "--mock", *proj]) == 0
    assert _count_codings(db_path) == 80

    # --- hard-stop resume: delete a subset, rerun refills exactly the gap ---
    db = Database(db_path)
    try:
        victims = [int(c["id"]) for c in db.iter_codings()][:10]
        placeholders = ",".join("?" for _ in victims)
        db._conn.execute(
            f"DELETE FROM codings WHERE id IN ({placeholders})", victims
        )
        db._conn.commit()
        assert sum(1 for _ in db.iter_codings()) == 70
    finally:
        db.close()

    assert cli.main(["code", "--mock", *proj]) == 0
    db = Database(db_path)
    try:
        codings = list(db.iter_codings())
        assert len(codings) == 80  # gap refilled, no duplicates
        keys = [
            (
                int(c["segment_id"]),
                int(c["coder_id"]),
                c["variable"],
                int(c["repeat_index"]),
            )
            for c in codings
        ]
        assert len(keys) == len(set(keys))
    finally:
        db.close()

    # --- analyze -> datasets exist and are non-empty -----------------------
    assert cli.main(["analyze", *proj]) == 0
    long_csv = root / "ergebnisse" / "datensatz.csv"
    wide_csv = root / "ergebnisse" / "datensatz_wide.csv"
    rel_json = root / "ergebnisse" / "reliabilitaet.json"
    assert long_csv.exists() and wide_csv.exists() and rel_json.exists()

    df = pd.read_csv(long_csv, dtype=str, keep_default_na=False)
    assert len(df) == 80

    # --- quote literality (AC#4): every quote is a literal substring --------
    db = Database(db_path)
    try:
        seg_text = {int(s["id"]): s["text"] for s in db.iter_segments()}
    finally:
        db.close()
    for _, row in df.iterrows():
        assert int(row["valid"]) == 1  # mock is always valid
        segment_text = seg_text[int(row["segment_id"])]
        for quote in filter(None, str(row["belege"]).split(" || ")):
            assert quote_in_segment(quote, segment_text)

    # --- float alpha per variable in [-1, 1] -------------------------------
    codebuch = load_codebuch(root / "codebuch.yaml")
    db = Database(db_path)
    try:
        pv_id = db.latest_prompt_version_id()
        report = reliability_report(
            db,
            codebuch,
            prompt_version_id=pv_id,
            segment_ids=None,
            coder_types=["llm"],
            n_bootstrap=50,
        )
    finally:
        db.close()
    for var in ("haltung", "fokus"):
        alpha = report.per_variable[var].alpha
        assert isinstance(alpha, float)
        assert -1.0 <= alpha <= 1.0


# --------------------------------------------------------------------------- #
# F5 — largest-remainder (Hare) stratified sample
# --------------------------------------------------------------------------- #
def test_f5_stratified_sample_largest_remainder():
    # 24 segments, 2 per month across 12 months, all dated.
    dated: list[dict] = []
    sid = 1
    for month in range(1, 13):
        for _ in range(2):
            dated.append({"id": sid, "date": f"2024-{month:02d}-05"})
            sid += 1
    # 25% of 24 == 6 — per-stratum banker's rounding used to collapse this to 1.
    assert len(workflow._stratified_sample(dated, 25.0, random.Random(12345))) == 6

    # A date-less corpus (single stratum) must behave identically (same k_total).
    undated = [{"id": s["id"], "date": None} for s in dated]
    assert len(workflow._stratified_sample(undated, 25.0, random.Random(12345))) == 6

    # Property: total sample size == round(N*pct/100) regardless of partitioning.
    for pct in (10.0, 25.0, 50.0, 75.0):
        expected = round(24 * pct / 100.0)
        assert len(workflow._stratified_sample(dated, pct, random.Random(1))) == expected
        assert len(workflow._stratified_sample(undated, pct, random.Random(1))) == expected

    # No unit is drawn twice within a stratum.
    ids = [s["id"] for s in workflow._stratified_sample(dated, 50.0, random.Random(7))]
    assert len(ids) == len(set(ids))


# --------------------------------------------------------------------------- #
# F2 (+F8) — dissent-only human codings must not yield a reportable human block
# --------------------------------------------------------------------------- #
def test_f2_dissens_only_human_not_reportable(tmp_path, capsys):
    root, _seg_ids, _pv = _build_review_project(
        tmp_path, stichprobe_prozent=0.0, dissens=True
    )
    proj = ["--projekt", str(root)]

    assert cli.main(["review", *proj]) == 0
    pl = pd.read_csv(
        root / "ergebnisse" / "pruefliste.csv", dtype=str, keep_default_na=False
    )
    assert set(pl["stratum"]) == {"dissens"}  # stichprobe 0 -> no random rows

    pl["haltung"] = "1"
    pl["fokus"] = "a"
    filled = root / "filled.csv"
    pl.to_csv(filled, index=False, encoding="utf-8")
    assert (
        cli.main(["review", *proj, "--import-datei", str(filled), "--codierer", "anna"])
        == 0
    )
    capsys.readouterr()  # drop earlier output

    assert cli.main(["analyze", *proj]) == 0
    err = capsys.readouterr().err
    rel = _load_rel(root)

    # F2: no reportable human-vs-LLM block, plus an explanation on stderr.
    assert "reportable_human_vs_llm" not in rel
    assert t("cli.analyze.warn_no_random_sample") in err
    # F8: the LLM-only block is honestly labelled as the full corpus.
    assert rel["reportable_llm"]["segment_set"] == "gesamter_korpus"
    assert rel["reportable_llm"]["n_segmente"] == 10


# --------------------------------------------------------------------------- #
# F8 — segment_set / n_segmente labelling
# --------------------------------------------------------------------------- #
def test_f8_segment_set_full_corpus(tmp_path):
    root, _seg_ids, _pv = _build_review_project(tmp_path)
    # No review -> no pruefliste at all -> whole-corpus computation.
    assert cli.main(["analyze", "--projekt", str(root)]) == 0
    rel = _load_rel(root)
    assert rel["reportable_llm"]["segment_set"] == "gesamter_korpus"
    assert rel["reportable_llm"]["n_segmente"] == 10
    assert rel["diagnostic_llm"]["segment_set"] == "gesamter_korpus"
    assert rel["diagnostic_llm"]["n_segmente"] == 10


def test_f8_segment_set_with_sample(tmp_path):
    root, _seg_ids, _pv = _build_review_project(
        tmp_path, stichprobe_prozent=30.0, dissens=True
    )
    proj = ["--projekt", str(root)]
    assert cli.main(["review", *proj]) == 0
    pl = pd.read_csv(
        root / "ergebnisse" / "pruefliste.csv", dtype=str, keep_default_na=False
    )
    n_zufall = int((pl["stratum"] == "zufall").sum())
    n_diag = int(pl["segment_id"].nunique())

    assert cli.main(["analyze", *proj]) == 0
    rel = _load_rel(root)
    assert rel["reportable_llm"]["segment_set"] == "zufallsstichprobe"
    assert rel["reportable_llm"]["n_segmente"] == n_zufall
    assert rel["diagnostic_llm"]["segment_set"] == "zufall_und_dissens"
    assert rel["diagnostic_llm"]["n_segmente"] == n_diag


# --------------------------------------------------------------------------- #
# F3 — honest import count + --ersetzen replace path
# --------------------------------------------------------------------------- #
def test_f3_reimport_honest_count_and_ersetzen(tmp_path, capsys):
    root, _seg_ids, _pv = _build_review_project(
        tmp_path, stichprobe_prozent=30.0, dissens=True
    )
    proj = ["--projekt", str(root)]
    assert cli.main(["review", *proj]) == 0
    pl = pd.read_csv(
        root / "ergebnisse" / "pruefliste.csv", dtype=str, keep_default_na=False
    )
    pl["haltung"] = "1"
    pl["fokus"] = "a"
    filled = root / "filled.csv"
    pl.to_csv(filled, index=False, encoding="utf-8")

    # First import: everything written, no skip notice.
    assert (
        cli.main(["review", *proj, "--import-datei", str(filled), "--codierer", "anna"])
        == 0
    )
    assert "skipped" not in capsys.readouterr().out

    # Re-import unchanged: all rows already present -> honestly reported as skipped.
    assert (
        cli.main(["review", *proj, "--import-datei", str(filled), "--codierer", "anna"])
        == 0
    )
    out2 = capsys.readouterr().out
    assert "skipped" in out2 and "--ersetzen" in out2

    # Correct one value + --ersetzen: the correction actually lands.
    seg_fix = int(pl.iloc[0]["segment_id"])
    pl.loc[0, "haltung"] = "2"
    pl.to_csv(filled, index=False, encoding="utf-8")
    assert (
        cli.main(
            [
                "review",
                *proj,
                "--import-datei",
                str(filled),
                "--codierer",
                "anna",
                "--ersetzen",
            ]
        )
        == 0
    )
    db = Database(root / "projekt.db")
    try:
        row = db._conn.execute(
            "SELECT value FROM codings c JOIN coders co ON c.coder_id = co.id "
            "WHERE co.name = 'anna' AND c.segment_id = ? AND c.variable = 'haltung'",
            (seg_fix,),
        ).fetchone()
        assert row["value"] == "2"
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# F10 — a nonexistent segment_id rejects the whole import, no stuck run
# --------------------------------------------------------------------------- #
def test_f10_bad_segment_id_rejected_nothing_imported(tmp_path):
    root, _seg_ids, _pv = _build_review_project(
        tmp_path, stichprobe_prozent=30.0, dissens=True
    )
    proj = ["--projekt", str(root)]
    assert cli.main(["review", *proj]) == 0
    pl = pd.read_csv(
        root / "ergebnisse" / "pruefliste.csv", dtype=str, keep_default_na=False
    )
    pl["haltung"] = "1"
    pl["fokus"] = "a"
    pl.loc[0, "segment_id"] = "99999"  # does not exist
    filled = root / "filled.csv"
    pl.to_csv(filled, index=False, encoding="utf-8")

    # KodiakError -> German message on stderr, exit code 1.
    assert (
        cli.main(["review", *proj, "--import-datei", str(filled), "--codierer", "carla"])
        == 1
    )

    db = Database(root / "projekt.db")
    try:
        n_human = db._conn.execute(
            "SELECT COUNT(*) AS n FROM codings c JOIN coders co ON c.coder_id = co.id "
            "WHERE co.type = 'human'"
        ).fetchone()["n"]
        n_phantom = db._conn.execute(
            "SELECT COUNT(*) AS n FROM codings WHERE segment_id = 99999"
        ).fetchone()["n"]
        stuck = db._conn.execute(
            "SELECT COUNT(*) AS n FROM runs r JOIN coders co ON r.coder_id = co.id "
            "WHERE co.type = 'human' AND r.status = 'running'"
        ).fetchone()["n"]
        assert n_human == 0  # nothing imported
        assert n_phantom == 0  # no phantom-segment rows
        assert stuck == 0  # no human run left 'running'
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# F2(b) — strict strata parsing
# --------------------------------------------------------------------------- #
def test_f2b_strict_strata_rejects_bad_stratum(tmp_path):
    root, _seg_ids, _pv = _build_review_project(
        tmp_path, stichprobe_prozent=30.0, dissens=True
    )
    proj = ["--projekt", str(root)]
    assert cli.main(["review", *proj]) == 0
    pl = pd.read_csv(
        root / "ergebnisse" / "pruefliste.csv", dtype=str, keep_default_na=False
    )
    pl.loc[0, "stratum"] = "sonstiges"  # neither 'zufall' nor 'dissens'
    pl.to_csv(root / "ergebnisse" / "pruefliste.csv", index=False, encoding="utf-8")
    # analyze must fail loudly rather than fold the bad row into the reportable set.
    assert cli.main(["analyze", *proj]) == 1


# --------------------------------------------------------------------------- #
# F14 — a codebook revert analyzes the ACTIVE codebook's pv, not MAX(id)
# --------------------------------------------------------------------------- #
def test_f14_revert_analyzes_active_codebook_pv(tmp_path):
    root = _build_project(tmp_path)
    proj = ["--projekt", str(root)]
    assert cli.main(["import", *proj]) == 0
    assert cli.main(["segment", *proj]) == 0

    orig = (root / "codebuch.yaml").read_text(encoding="utf-8")
    assert cli.main(["code", "--mock", *proj]) == 0  # pv1 (original codebook)

    # Change the codebook (comment-only edit still changes the raw-text hash) -> pv2.
    (root / "codebuch.yaml").write_text(orig + "\n# revision 2\n", encoding="utf-8")
    assert cli.main(["code", "--mock", *proj]) == 0  # pv2 (changed codebook)

    # REVERT to the original codebook -> active hash == pv1 again.
    (root / "codebuch.yaml").write_text(orig, encoding="utf-8")
    assert cli.main(["analyze", *proj]) == 0

    db = Database(root / "projekt.db")
    try:
        active_hash = prompt_version_hash(
            render_template_text(), read_codebuch_raw(root / "codebuch.yaml")
        )
        active_pv = int(
            db._conn.execute(
                "SELECT id FROM prompt_versions WHERE hash = ?", (active_hash,)
            ).fetchone()["id"]
        )
        latest = db.latest_prompt_version_id()
    finally:
        db.close()

    rel = _load_rel(root)
    assert latest != active_pv  # the revert really did leave a newer pv behind
    assert rel["prompt_version_id"] == active_pv  # analyze used the active pv


# --------------------------------------------------------------------------- #
# F9 — human codings only under an older pv: skip block, warn, no LLM-only alpha
#      mislabelled as human-vs-LLM
# --------------------------------------------------------------------------- #
def test_f9_human_codings_only_under_older_pv(tmp_path, capsys):
    root, seg_ids, pv = _build_review_project(
        tmp_path, stichprobe_prozent=30.0, dissens=True
    )
    # Attach a human coding under a DIFFERENT (older-style) prompt version, so a
    # human coder exists but has NO codings for the analyzed pv.
    db = Database(root / "projekt.db")
    try:
        other_pv = db.get_or_create_prompt_version(
            hash="deadbeef", template_text="t", codebook_yaml="c"
        )
        human = db.get_or_create_coder(type="human", name="anna")
        run = db.create_run(coder_id=human, prompt_version_id=other_pv)
        db.insert_coding(
            segment_id=seg_ids[0],
            coder_id=human,
            run_id=run,
            prompt_version_id=other_pv,
            variable="haltung",
            value="1",
            quotes=[],
            rationale=None,
            raw_response="",
            valid=True,
            error=None,
            repeat_index=0,
        )
        db.finish_run(run, status="ok", stats={})
    finally:
        db.close()

    proj = ["--projekt", str(root)]
    assert cli.main(["review", *proj]) == 0
    capsys.readouterr()
    assert cli.main(["analyze", *proj]) == 0
    err = capsys.readouterr().err
    rel = _load_rel(root)

    # Human coder exists but not for the analyzed pv -> block skipped + warning.
    assert "reportable_human_vs_llm" not in rel
    assert t("cli.analyze.warn_human_old_version") in err


# --------------------------------------------------------------------------- #
# F1 (CLI surface) — a paused model run must be visible on the console
# --------------------------------------------------------------------------- #
def test_f1_provider_failure_surfaces_on_console(tmp_path, capsys, monkeypatch):
    root, _seg_ids, _pv = _build_review_project(tmp_path)
    proj = ["--projekt", str(root)]

    def _fake_run_coding(*args, **kwargs):
        return {
            "model-a": {
                "n_ok": 3,
                "n_invalid": 0,
                "n_calls": 3,
                "tokens": 0,
                "kosten_eur": 0.0,
                "n_provider_fehler": 2,
                "fehler": t(
                    "error.coding.ollama_unreachable",
                    exc="curl: (7) connection refused",
                ),
            },
            "model-b": {
                "n_ok": 6,
                "n_invalid": 0,
                "n_calls": 6,
                "tokens": 0,
                "kosten_eur": 0.0,
                "n_provider_fehler": 0,
            },
        }

    # cmd_code delegates to workflow.run_code, which calls run_coding; patch the
    # name workflow resolves so the paused stats surface on the console.
    monkeypatch.setattr(workflow, "run_coding", _fake_run_coding)
    assert cli.main(["code", *proj]) == 1
    captured = capsys.readouterr()
    assert "paused" in captured.err  # EN default rendering of cli.code.paused
    assert "Ollama" in captured.err
    assert "model-b" not in captured.err  # healthy model raises no warning


# --------------------------------------------------------------------------- #
# AC#13 — a project with sprache: de renders CLI output in German
# --------------------------------------------------------------------------- #
def test_sprache_de_renders_german_output(tmp_path, capsys):
    root = _build_project(tmp_path)
    # Switch the project language to German (EN stays the process-wide default).
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    cfg["sprache"] = "de"
    (root / "config.yaml").write_text(
        yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    proj = ["--projekt", str(root)]

    assert cli.main(["import", *proj]) == 0
    out = capsys.readouterr().out

    # cmd_import set_language(config.sprache) -> the result line renders in German.
    i18n.set_language("de")
    expected_de = t("cli.import.result", n_new=20, n_skip=0)
    i18n.set_language("en")
    assert expected_de in out
    assert expected_de != t("cli.import.result", n_new=20, n_skip=0)  # EN differs


# --------------------------------------------------------------------------- #
# M3 — full pilot → review → analyze flow (pilot, order test, confusion, HTML)
# --------------------------------------------------------------------------- #
def _build_m3_project(tmp_path: Path) -> Path:
    """Scratch project (two mock coders) with a pruefung block that exercises M3.

    ``stichprobe_prozent`` is deliberately below ``stichprobe_min_n`` so the
    review draw demonstrably honours the absolute minimum (5 > round(20*5%)=1).
    """
    root = tmp_path / "projekt"
    (root / "ergebnisse").mkdir(parents=True, exist_ok=True)
    config = {
        "projekt": {"name": "m3-e2e"},
        "import": {
            "importer": "generic_csv",
            "params": {
                "datei": str((EXAMPLES / "beispiel_daten.csv").resolve()),
                "spalten": {
                    "id": "id",
                    "text": "text",
                    "datum": "datum",
                    "meta": ["quelle"],
                },
            },
        },
        "segmentierung": {"strategie": "ganzer_text"},
        "modelle": [
            {"name": "mock-a", "provider": "mock"},
            {"name": "mock-b", "provider": "mock"},
        ],
        "codierung": {"wiederholungen": 1},
        "pruefung": {
            "stichprobe_prozent": 5,
            "stichprobe_min_n": 5,
            "dissens_faelle_einschliessen": True,
        },
        "auswertung": {"zeiteinheit": "keine"},
    }
    (root / "config.yaml").write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (root / "codebuch.yaml").write_text(
        (EXAMPLES / "beispiel_codebuch.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return root


def test_m3_e2e_pilot_review_analyze(tmp_path, capsys):
    root = _build_m3_project(tmp_path)
    proj = ["--projekt", str(root)]
    db_path = root / "projekt.db"
    erg = root / "ergebnisse"

    assert cli.main(["import", *proj]) == 0
    assert cli.main(["segment", *proj]) == 0

    # --- pilot --mock --reihenfolge-test --n 10 -----------------------------
    assert cli.main(["pilot", "--mock", "--reihenfolge-test", "--n", "10", *proj]) == 0
    out = capsys.readouterr().out
    assert t("cli.pilot.konsistenz_titel") in out  # diagnostic table printed
    assert (erg / "pilotstichprobe.csv").exists()
    pilot_csv = pd.read_csv(erg / "pilotstichprobe.csv")
    assert len(pilot_csv) == 10

    # Two prompt versions: original + permuted (order test).
    db = Database(db_path)
    try:
        active_hash = prompt_version_hash(
            render_template_text(), read_codebuch_raw(root / "codebuch.yaml")
        )
        active_pv = int(
            db._conn.execute(
                "SELECT id FROM prompt_versions WHERE hash = ?", (active_hash,)
            ).fetchone()["id"]
        )
        all_pv = [
            int(r["id"])
            for r in db._conn.execute("SELECT id FROM prompt_versions").fetchall()
        ]
        assert len(all_pv) == 2
        pv2 = next(p for p in all_pv if p != active_pv)
        # Pilot coded the 10 sampled segments under each pv.
        assert db.count_codings(prompt_version_id=active_pv) == 40  # 10 x2 x2
        assert db.count_codings(prompt_version_id=pv2) == 40
    finally:
        db.close()

    # --- code --mock: resume fills the complement under the ACTIVE pv --------
    assert cli.main(["code", "--mock", *proj]) == 0
    db = Database(db_path)
    try:
        assert db.count_codings(prompt_version_id=active_pv) == 80  # all 20 x2 x2
        # The permuted order-test codings are untouched (diagnostic only).
        assert db.count_codings(prompt_version_id=pv2) == 40
    finally:
        db.close()

    # --- review: the Prüfliste honours stichprobe_min_n ---------------------
    assert cli.main(["review", *proj]) == 0
    pl = pd.read_csv(erg / "pruefliste.csv", dtype=str, keep_default_na=False)
    assert int((pl["stratum"] == "zufall").sum()) == 5  # min_n dominated

    # --- fill the Prüfliste for two human coders and import -----------------
    pl["haltung"] = "1"
    pl["fokus"] = "produktivitaet"
    filled = root / "filled.csv"
    pl.to_csv(filled, index=False, encoding="utf-8")
    for name in ("anna", "bea"):
        assert (
            cli.main(
                ["review", *proj, "--import-datei", str(filled), "--codierer", name]
            )
            == 0
        )

    # --- analyze: JSON + confusion (stdout) + HTML + document reports -------
    capsys.readouterr()
    assert cli.main(["analyze", *proj]) == 0
    out = capsys.readouterr().out
    assert t("cli.analyze.confusion_titel") in out  # confusion printed
    rel = _load_rel(root)
    assert rel["prompt_version_id"] == active_pv  # order-test pv excluded
    assert (erg / "reliabilitaet.json").exists()
    assert (erg / "reliabilitaet.html").exists()
    assert list((erg / "reports").glob("*.html"))  # document reports written

    # --- datensatz quotes are still literal substrings of their segment -----
    df = pd.read_csv(erg / "datensatz.csv", dtype=str, keep_default_na=False)
    db = Database(db_path)
    try:
        seg_text = {int(s["id"]): s["text"] for s in db.iter_segments()}
    finally:
        db.close()
    for _, row in df.iterrows():
        segment_text = seg_text[int(row["segment_id"])]
        for quote in filter(None, str(row["belege"]).split(" || ")):
            assert quote_in_segment(quote, segment_text)


def test_m3_pre_schema_db_gains_notizen_on_open(tmp_path):
    """A database from a pre-M3 schema gains the notizen table on next open."""
    root = _build_m3_project(tmp_path)
    proj = ["--projekt", str(root)]
    assert cli.main(["import", *proj]) == 0
    assert cli.main(["segment", *proj]) == 0
    db_path = root / "projekt.db"

    # Simulate a pre-M3 database: drop the notizen table entirely.
    db = Database(db_path)
    db._conn.execute("DROP TABLE IF EXISTS notizen")
    db._conn.commit()
    db.close()

    # Reopen: idempotent init_schema (CREATE TABLE IF NOT EXISTS) re-adds it.
    db = Database(db_path)
    db.init_schema()
    try:
        seg_id = int(next(db.iter_segments())["id"])
        coder_id = db.get_or_create_coder(type="human", name="x")
        nid = db.add_notiz(
            segment_id=seg_id, coder_id=coder_id, typ="unsicher", text="hm"
        )
        assert [r["id"] for r in db.list_notizen(segment_id=seg_id)] == [nid]
    finally:
        db.close()
