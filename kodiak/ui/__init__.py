"""Streamlit UI package (M2).

Every module in this package may import ``streamlit`` (core ``kodiak`` modules
must not). Page modules expose ``render(...)`` functions that ``app.py`` imports
lazily so the entry point stays importable while sibling page modules are being
built.
"""
