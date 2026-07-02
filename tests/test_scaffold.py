"""Smoke test: package imports. Real tests come with M1/M5 (plan §11)."""

import kodiak


def test_version():
    assert kodiak.__version__
