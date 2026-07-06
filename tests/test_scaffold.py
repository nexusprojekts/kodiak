"""Smoke test: package imports + packaging invariants (plan §11)."""

from pathlib import Path

import kodiak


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
