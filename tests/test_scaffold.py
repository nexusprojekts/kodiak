"""Smoke test: package imports + packaging invariants (plan §11)."""

from pathlib import Path

import kodiak
from kodiak import cli
from kodiak.config import load_codebuch, load_config, project_paths


def test_version():
    assert kodiak.__version__


def test_templates_ship_inside_package():
    """Reports templates must live inside the wheel (``kodiak/templates``).

    Guards the M5 move of ``templates/`` into the package: a self-contained
    wheel needs the Jinja2 report templates on the package import path, not at
    the repo root.
    """
    from kodiak import reports

    package_dir = Path(kodiak.__file__).resolve().parent
    templates_dir = package_dir / "templates"

    assert templates_dir.is_dir()
    # The renderer resolves templates from inside the package.
    assert reports._TEMPLATES_DIR == templates_dir
    # All shipped report templates are present.
    for name in (
        "report_dokument.html.j2",
        "report_reliabilitaet.html.j2",
        "methodenbericht.md.j2",
    ):
        assert (templates_dir / name).is_file()


def test_init_starter_files_ship_inside_package():
    """The ``init`` starter config/codebook must live inside the wheel (F02).

    An installed package needs the starter YAMLs on the import path so ``kodiak
    init`` produces a usable, config-bearing project — the repo-root
    ``examples/`` dir is not shipped in the wheel.
    """
    package_dir = Path(kodiak.__file__).resolve().parent
    examples_dir = package_dir / "examples"

    assert (examples_dir / "beispiel_config.yaml").is_file()
    assert (examples_dir / "beispiel_codebuch.yaml").is_file()
    # The CLI resolves the starter files from inside the package, not repo root.
    assert cli._EXAMPLES_DIR == examples_dir
    assert cli._EXAMPLES_DIR.resolve().is_relative_to(package_dir)


def test_packaged_starter_files_match_repo_root():
    """The packaged starter YAMLs are byte-identical to the repo-root originals
    (README tutorial corpus), so the two copies cannot silently drift."""
    package_dir = Path(kodiak.__file__).resolve().parent
    repo_root = Path(__file__).resolve().parents[1]
    for name in ("beispiel_config.yaml", "beispiel_codebuch.yaml"):
        original = repo_root / "examples" / name
        if not original.is_file():
            continue  # installed layout: repo-root examples absent, nothing to diff
        assert (package_dir / "examples" / name).read_bytes() == original.read_bytes()


def test_cmd_init_creates_loadable_config_and_codebook(tmp_path, monkeypatch):
    """End-to-end guard for F02: ``kodiak init`` must produce a config.yaml and
    codebuch.yaml that load, not an empty, config-less project."""
    monkeypatch.chdir(tmp_path)

    ret = cli.main(["init", "demo"])
    assert ret == 0

    paths = project_paths(tmp_path / "projekte" / "demo")
    assert paths.config_yaml.exists()
    assert paths.codebuch_yaml.exists()
    # The copied starters are valid inputs to the pipeline.
    assert load_config(paths.config_yaml) is not None
    assert load_codebuch(paths.codebuch_yaml) is not None
