"""Groww App Review Pulse: Streamlit entry point.

Five pages, each answering one question for the PM who owns the app:
This week (what's hurting users?), Trends (better or worse?), Reviews (show me),
Did it work? (did complaints fall after we acted?), How it works (can I trust it?).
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
from dashboard.config import PUBLIC_LINKS, load_config
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import coverage_by_week, default_week, week_options, week_range_label
from dashboard.ui import inject_css

st.set_page_config(page_title="Groww App Review Pulse", page_icon="📊", layout="wide")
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


# Week selection, kept in sync with ?week= so a link opens a specific week
requested = st.query_params.get("week")
start = requested if requested in weeks else default_week(db, weeks)

with st.sidebar:
    st.markdown("### 📊 App Review Pulse")
    st.markdown('<p class="muted" style="margin-top:-8px">Groww · updated every Monday</p>', unsafe_allow_html=True)
    selected_week = st.selectbox("Week", weeks, index=weeks.index(start), format_func=_week_label,
                                 help="Weeks run Monday to Sunday. Every page shows the week picked here.")
if st.query_params.get("week") != selected_week:
    st.query_params["week"] = selected_week

# First visit: say what this is and where to start, then get out of the way
if not st.session_state.get("intro_dismissed"):
    with st.container(key="callout-info-intro"):
        st.markdown(
            "**A weekly pulse of Groww's app reviews, for the product team.** Every Monday an AI agent reads the "
            "week's App Store and Play Store reviews and finds what's hurting users most, whether it's unusual, "
            "and what to do about it. Start with **This week**. "
            f"[See the weekly Doc]({PUBLIC_LINKS['pulse_doc']}) · [How it's built]({PUBLIC_LINKS['github']})"
        )
        if st.button("Got it", key="intro-ok", type="tertiary"):
            st.session_state["intro_dismissed"] = True
            st.rerun()


def _page(module, title, icon, url_path, default=False):
    def _run():
        module.render(db, selected_week)
    _run.__name__ = url_path
    return st.Page(_run, title=title, icon=icon, url_path=url_path, default=default)


nav.PAGES.update({
    "this_week": _page(this_week, "This week", ":material/today:", "this-week", default=True),
    "trends": _page(trends, "Trends", ":material/trending_up:", "trends"),
    "reviews": _page(reviews, "Reviews", ":material/forum:", "reviews"),
    "did_it_work": _page(did_it_work, "Did it work?", ":material/task_alt:", "did-it-work"),
    "how_it_works": _page(how_it_works, "How it works", ":material/info:", "how-it-works"),
})
st.navigation(list(nav.PAGES.values())).run()
