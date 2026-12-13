"""Page registry, so one page can send the reader to another (st.switch_page)."""
PAGES: dict = {}


def go(name: str, **state) -> None:
    import streamlit as st
    st.session_state.update(state)
    st.switch_page(PAGES[name])
