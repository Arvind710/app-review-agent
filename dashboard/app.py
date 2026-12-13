"""Groww App Review Pulse: Streamlit entry point.

Five pages, each answering one question for the people the pulse serves (product,
support, leadership): This week (what are users talking about, and what to fix?),
Trends (better or worse? which release?), Problem tracker (are the flagged problems
going away?), Reviews (what exactly did they say?), How it works (can I trust it?).
Each page module exposes render(db, iso_week).
"""
import os

# pyarrow's bundled mimalloc segfaults intermittently on macOS when Streamlit
# serializes dataframes across script-run threads; must be set before pyarrow
# is imported (streamlit imports it transitively).
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")

import streamlit as st

from dashboard import nav
from dashboard.app_pages import did_it_work, how_it_works, reviews, this_week, trends
from dashboard.config import load_config
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import coverage_by_week, default_week, week_options, week_range_label
from dashboard.ui import inject_css

st.set_page_config(page_title="Groww App Review Pulse", page_icon="📊", layout="wide",
                   initial_sidebar_state="expanded")
inject_css()

cfg = load_config()
db = ReadOnlyDB(cfg.db_path)

weeks = week_options(db)
if not weeks:
    st.error("No weekly runs in the database yet. Run the pipeline first: `uv run python cli.py run`.")
    st.stop()

cov = coverage_by_week(db)


def _week_label(w: str) -> str:
    tags = []
    if w == weeks[0]:
        tags.append("latest")
    c = cov.get(w)
    if c is None or c.total == 0:
        tags.append("no reviews")
    elif not c.complete:
        tags.append("App Store only")
    return week_range_label(w) + (f"  ·  {', '.join(tags)}" if tags else "")


# Week selection. The picker owns its value through a session key: passing a
# changing index= instead makes Streamlit treat it as a new widget, so every
# other pick was lost. ?week= seeds it, so a shared link opens that week.
# The pick is also kept in a plain key ("week"): Streamlit drops a widget's
# state when st.switch_page leaves the page mid-run (e.g. "Read these reviews"),
# and switch_page clears ?week=, so without the copy the picker fell back to
# the latest week.
requested = st.query_params.get("week")
if st.session_state.get("week") not in weeks:
    st.session_state["week"] = requested if requested in weeks else default_week(db, weeks)
st.session_state["selected_week"] = st.session_state["week"]


def _keep_week():
    st.session_state["week"] = st.session_state["selected_week"]


def _page(module, title, icon, url_path, default=False):
    def _run():
        module.render(db, st.session_state["selected_week"])
    _run.__name__ = url_path
    return st.Page(_run, title=title, icon=icon, url_path=url_path, default=default)


nav.PAGES.update({
    "this_week": _page(this_week, "This week", ":material/today:", "this-week", default=True),
    "trends": _page(trends, "Trends", ":material/trending_up:", "trends"),
    "did_it_work": _page(did_it_work, "Problem tracker", ":material/task_alt:", "problem-tracker"),
    "reviews": _page(reviews, "Reviews", ":material/forum:", "reviews"),
    "how_it_works": _page(how_it_works, "How it works", ":material/info:", "how-it-works"),
})
# The sidebar is drawn by hand so the title and week picker sit above the pages
current_page = st.navigation(list(nav.PAGES.values()), position="hidden")

with st.sidebar:
    st.markdown("### 📊 App Review Pulse")
    st.markdown('<p class="muted" style="margin-top:-8px">Groww · updated every Monday</p>', unsafe_allow_html=True)
    st.selectbox("Select week", weeks, key="selected_week", format_func=_week_label, on_change=_keep_week,
                 help="Weeks run Monday to Sunday. Every page shows the week picked here.")
    st.divider()
    for page in nav.PAGES.values():
        st.page_link(page, label=page.title, icon=page.icon)
if st.query_params.get("week") != st.session_state["selected_week"]:
    st.query_params["week"] = st.session_state["selected_week"]

current_page.run()
