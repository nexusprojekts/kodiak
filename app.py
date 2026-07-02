"""Streamlit entry point (M2). Run with: streamlit run app.py

Implements onboarding wizard + dashboard, see docs/PROJEKTPLAN.md §7.
"""

import streamlit as st

st.set_page_config(page_title="kodiak", layout="wide")
st.title("kodiak")
st.info(
    "Noch nicht implementiert — dieses Repository enthält bisher das "
    "Projektgerüst. Bauplan: docs/PROJEKTPLAN.md (Milestone M2)."
)
