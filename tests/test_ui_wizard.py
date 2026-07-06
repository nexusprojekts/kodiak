"""AppTest-driven tests for the onboarding wizard and its section forms.

These exercise :mod:`kodiak.ui.wizard` (+ :mod:`kodiak.ui.forms`) through
``streamlit.testing.v1.AppTest``. Driver functions passed to
``AppTest.from_function`` run in a fresh namespace: they capture neither the
enclosing module globals nor closure variables, so every driver imports what it
needs internally and derives the project from the (chdir-ed) working directory
and ``st.session_state``. Tests run with the EN default language pinned by
``tests/conftest.py``; the language-switch test sets DE explicitly.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from streamlit.testing.v1 import AppTest

from kodiak import config as cfgmod
from kodiak.i18n import t
from kodiak.ui import state

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLE_CSV = _REPO_ROOT / "examples" / "beispiel_daten.csv"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _make_project(name: str = "proj", *, sprache: str = "en", **cfg_kwargs):
    """Create a project tree + config.yaml in the current (chdir-ed) directory."""
    paths = cfgmod.init_project(name)
    config = cfgmod.Config(
        projekt=cfgmod.ProjektConfig(name=name), sprache=sprache, **cfg_kwargs
    )
    cfgmod.save_config(config, paths.config_yaml)
    return paths


# --------------------------------------------------------------------------- #
# Landing / project creation
# --------------------------------------------------------------------------- #
def test_landing_renders_and_creates_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def driver():
        from kodiak.ui import wizard

        wizard.render_landing()

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception
    # EN intro is present (rendered via st.write -> markdown).
    intro = " ".join(m.value for m in at.markdown)
    assert "codes large text corpora" in intro
    assert "Welcome to kodiak" in [x.value for x in at.title]

    at.text_input(key="landing_name").set_value("mytest").run()
    at.button(key="landing_create").click().run()
    assert not at.exception

    proj = tmp_path / "projekte" / "mytest"
    assert (proj / "config.yaml").exists()
    assert (proj / "daten" / "eingang").is_dir()
    assert (proj / "daten" / "extern").is_dir()
    assert (proj / "ergebnisse").is_dir()

    ui_state = json.loads((proj / ".ui_state.json").read_text(encoding="utf-8"))
    assert ui_state["wizard_step"] == 2

    # The saved config is valid and carries the project name.
    saved = cfgmod.load_config(proj / "config.yaml")
    assert saved.projekt.name == "mytest"


def test_landing_invalid_name_shows_error_and_creates_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def driver():
        from kodiak.ui import wizard

        wizard.render_landing()

    at = AppTest.from_function(driver, default_timeout=15).run()
    at.text_input(key="landing_name").set_value("bad name!").run()
    at.button(key="landing_create").click().run()
    assert not at.exception

    errors = [e.value for e in at.error]
    assert any("Invalid project name" in e for e in errors)
    # Nothing was created: init_project is never reached.
    assert not (tmp_path / "projekte").exists()


# --------------------------------------------------------------------------- #
# Step 2 — data source (CSV column mapping + test import)
# --------------------------------------------------------------------------- #
def test_step2_csv_mapping_and_test_import(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project()
    state.ui_state_save(paths, wizard_step=2)
    shutil.copy(_EXAMPLE_CSV, paths.eingang / "beispiel_daten.csv")

    def driver():
        import streamlit as st
        from kodiak.ui import state, wizard

        st.session_state["projekt"] = "proj"
        wizard.render(state.get_paths())

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception

    # No importer configured yet → the selectbox defaults to generic_csv (even
    # though bundestag_opendata alphabetically precedes it in the registry).
    assert at.selectbox(key="wiz_ds__importer").value == "generic_csv"

    # Column selectboxes are populated from the CSV header.
    id_opts = at.selectbox(key="wiz_ds__col_id").options
    text_opts = at.selectbox(key="wiz_ds__col_text").options
    for col in ("id", "datum", "quelle", "text"):
        assert col in id_opts
    assert "text" in text_opts

    # The test-import button previews the documents (never touches the DB).
    at.button(key="wiz_ds__test_import").click().run()
    assert not at.exception
    result_line = " ".join(m.value for m in at.markdown)
    assert "document(s) read" in result_line
    assert len(at.dataframe) >= 1
    # No documents were written to the project database.
    db = state.get_db(paths)
    assert db.count_documents() == 0


# --------------------------------------------------------------------------- #
# Step 5 — models
# --------------------------------------------------------------------------- #
def test_step5_add_model_shows_few_coders_warning(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project()
    state.ui_state_save(paths, wizard_step=5)

    def driver():
        import streamlit as st
        from kodiak.ui import state, wizard

        st.session_state["projekt"] = "proj"
        wizard.render(state.get_paths())

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception
    # No models yet -> the "no active model" error is shown.
    assert any("No active model" in e.value for e in at.error)

    at.button(key="wiz_mdl__add_model").click().run()
    assert not at.exception
    warnings = [w.value for w in at.warning]
    assert any("Fewer than 3 active coders" in w for w in warnings)


def test_step5_mock_connection_test_succeeds(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project(
        modelle=[cfgmod.ModellConfig(name="mockmodel", provider="mock")]
    )
    state.ui_state_save(paths, wizard_step=5)

    def driver():
        import streamlit as st
        from kodiak.ui import state, wizard

        st.session_state["projekt"] = "proj"
        wizard.render(state.get_paths())

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception

    test_buttons = [b for b in at.button if b.label == t("ui.wizard.step5.test")]
    assert test_buttons, "connection-test button not found"
    test_buttons[0].click().run()
    assert not at.exception
    assert any("Connection OK" in s.value for s in at.success)


# --------------------------------------------------------------------------- #
# Step 6 — reliability & review (stichprobe_min_n)
# --------------------------------------------------------------------------- #
def test_step6_min_n_input_persists(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project()
    state.ui_state_save(paths, wizard_step=6)

    def driver():
        import streamlit as st
        from kodiak.ui import state, wizard

        st.session_state["projekt"] = "proj"
        wizard.render(state.get_paths())

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception

    # The minimum-sample-size input is present with the §9.4 label and defaults
    # to 0 (inactive).
    min_n = at.number_input(key="wiz_prf__min_n")
    assert min_n.label == t("ui.wizard.step6.min_n")
    assert min_n.value == 0
    min_n.set_value(12).run()
    assert not at.exception

    # Save & next writes the changed value into config.yaml.
    at.button(key="wiz_prf__submit").click().run()
    assert not at.exception

    reloaded = cfgmod.load_config(paths.config_yaml)
    assert reloaded.pruefung.stichprobe_min_n == 12


def test_step6_gefiltert_fields_hidden_when_filter_inactive(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project()  # relevance filter off by default
    state.ui_state_save(paths, wizard_step=6)

    def driver():
        import streamlit as st
        from kodiak.ui import state, wizard

        st.session_state["projekt"] = "proj"
        wizard.render(state.get_paths())

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception

    keys = [w.key for w in at.number_input]
    assert "wiz_prf__gef_prozent" not in keys
    assert "wiz_prf__gef_min_n" not in keys


def test_step6_gefiltert_fields_visible_and_persist_when_filter_active(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project(
        relevanzfilter=cfgmod.RelevanzfilterConfig(
            aktiv=True, methode="schlagwoerter", schlagwoerter=["a"]
        )
    )
    state.ui_state_save(paths, wizard_step=6)

    def driver():
        import streamlit as st
        from kodiak.ui import state, wizard

        st.session_state["projekt"] = "proj"
        wizard.render(state.get_paths())

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception

    # Both discarded-sample inputs render with the §9 labels.
    prozent = at.number_input(key="wiz_prf__gef_prozent")
    min_n = at.number_input(key="wiz_prf__gef_min_n")
    assert prozent.label == t("ui.wizard.step6.gefiltert_prozent")
    assert min_n.label == t("ui.wizard.step6.gefiltert_min_n")

    # Change both, save, and confirm the round-trip into config.yaml.
    prozent.set_value(12.0).run()
    at.number_input(key="wiz_prf__gef_min_n").set_value(7).run()
    at.button(key="wiz_prf__submit").click().run()
    assert not at.exception

    reloaded = cfgmod.load_config(paths.config_yaml)
    assert reloaded.pruefung.gefiltert_prozent == 12.0
    assert reloaded.pruefung.gefiltert_min_n == 7


# --------------------------------------------------------------------------- #
# Step 4 — multi-select helper (Mehrfachnennung)
# --------------------------------------------------------------------------- #
def _step4_driver():
    import streamlit as st
    from kodiak.ui import state, wizard

    st.session_state["projekt"] = "proj"
    wizard.render(state.get_paths())


_EXISTING_CODEBUCH_YAML = """\
kontext: "Test"
variablen:
  - name: thema_x
    typ: nominal
    kategorien:
      - wert: ja
        label: Ja
      - wert: nein
        label: Nein
"""


def test_step4_mehrfach_helper_generates_binary_variables(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project()
    state.ui_state_save(paths, wizard_step=4)

    at = AppTest.from_function(_step4_driver, default_timeout=15).run()
    assert not at.exception

    # The helper renders in step 4 (widgets inside the collapsed expander).
    prefix = at.text_input(key="wiz_cb__mf_prefix")
    assert prefix.label == t("ui.wizard.step4.mehrfach_prefix")
    assert prefix.value == "thema"

    at.text_area(key="wiz_cb__mf_kategorien").set_value(
        "Wirtschaft\nUmwelt & Klima\n"
    ).run()
    at.button(key="wiz_cb__mf_erzeugen").click().run()
    assert not at.exception
    assert any(
        t("ui.wizard.step4.mehrfach_erzeugt", n=2) in s.value for s in at.success
    )

    # The draft in the YAML tab now parses and carries the two generated
    # variables — nominal, ja/nein, empty definitions (user fills them later).
    draft = at.text_area(key="wiz_cb__yaml").value
    cb = cfgmod.codebuch_from_yaml(draft)
    assert cb.variablen_namen() == ["thema_wirtschaft", "thema_umwelt_klima"]
    for var in cb.variablen:
        assert var.typ == "nominal"
        assert var.erlaubte_werte_str() == ["ja", "nein"]
        assert [k.definition for k in var.kategorien] == ["", ""]
    # No auto-save: the codebook file still does not exist (submit is manual).
    assert not paths.codebuch_yaml.exists()


def test_step4_mehrfach_skips_existing_and_duplicate_names(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project()
    paths.codebuch_yaml.write_text(_EXISTING_CODEBUCH_YAML, encoding="utf-8")
    state.ui_state_save(paths, wizard_step=4)

    at = AppTest.from_function(_step4_driver, default_timeout=15).run()
    assert not at.exception

    # "X!" slugs to the existing thema_x (skipped), the second "x" is an
    # in-input duplicate (skipped), only "Y" is appended.
    at.text_area(key="wiz_cb__mf_kategorien").set_value("X!\nx\nY").run()
    at.button(key="wiz_cb__mf_erzeugen").click().run()
    assert not at.exception
    assert any(
        t("ui.wizard.step4.mehrfach_erzeugt", n=1) in s.value for s in at.success
    )

    draft = at.text_area(key="wiz_cb__yaml").value
    cb = cfgmod.codebuch_from_yaml(draft)
    assert cb.variablen_namen() == ["thema_x", "thema_y"]
    # The codebook file on disk is untouched (no auto-save).
    assert (
        paths.codebuch_yaml.read_text(encoding="utf-8") == _EXISTING_CODEBUCH_YAML
    )


# --------------------------------------------------------------------------- #
# Step 5 — per-model seed round-trips through the form struct (F07)
# --------------------------------------------------------------------------- #
def test_models_form_preserves_seed_none_and_custom():
    """`_init_models_struct` + `_build_modell` must not reset a per-model seed.

    Before the fix the form never read/wrote `seed`, so submitting step 5 reset
    ANY per-model seed (incl. a deliberate None that disables the fixed seed)
    back to the default 42.
    """
    from kodiak.ui import forms

    cfg = cfgmod.Config(
        projekt=cfgmod.ProjektConfig(name="p"),
        modelle=[
            cfgmod.ModellConfig(name="a", provider="mock", seed=None),
            cfgmod.ModellConfig(name="b", provider="mock", seed=7),
            cfgmod.ModellConfig(name="c", provider="mock"),  # default 42
        ],
    )
    struct = forms._init_models_struct(cfg)
    rebuilt = [forms._build_modell(m) for m in struct["modelle"]]
    assert [m.seed for m in rebuilt] == [None, 7, 42]


# --------------------------------------------------------------------------- #
# Language switch
# --------------------------------------------------------------------------- #
def test_language_de_renders_german_label(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = _make_project(sprache="de")
    state.ui_state_save(paths, wizard_step=1)

    def driver():
        import streamlit as st
        from kodiak import i18n
        from kodiak.ui import state, wizard

        i18n.set_language("de")
        st.session_state["projekt"] = "proj"
        wizard.render(state.get_paths())

    at = AppTest.from_function(driver, default_timeout=15).run()
    assert not at.exception
    assert "Einrichtungs-Assistent" in [x.value for x in at.title]
