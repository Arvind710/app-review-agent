"""Groww App Review Pulse: Streamlit entry point.

Five pages, each answering one question for the people the pulse serves (product,
support, leadership): This week (what are users talking about, and what to fix?),
Trends (better or worse? which release?), Reviews (what exactly did they say?),
Did it work? (are the flagged problems going away?), How it works (can I trust it?).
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
# Register pages before the intro, so its buttons can switch to them
current_page = st.navigation(list(nav.PAGES.values()))

# First visit: what this is, then a starting point for each kind of reader
if not st.session_state.get("intro_dismissed"):
    with st.container(key="callout-info-intro"):
        st.markdown(
            "**What users say about Groww, every week, in one page.** Every Monday an AI agent reads the "
            "week's App Store and Play Store reviews, groups them into themes, and writes a pulse: "
            "what people talk about most, what they said, and three things to do next."
        )
        st.markdown("**Start where your question is:**")
        roles = [
            ("Product", "What should we fix first?", "this_week", {}),
            ("Support", "What are users saying and asking?", "reviews", {"reviews_scope": "week", "reviews_kind": "All reviews"}),
            ("Leadership", "Are we getting better or worse?", "trends", {}),
        ]
        for col, (who, question, page, state) in zip(st.columns(3), roles):
            with col:
                if st.button(f"**{who}** · {question}", key=f"intro-{page}", width="stretch"):
                    st.session_state["intro_dismissed"] = True
                    nav.go(page, **state)
        st.markdown(
            f'<p class="muted">Built by Arvind Chaudhary as a portfolio project, from public store reviews only. '
            f'<a href="{PUBLIC_LINKS["pulse_doc"]}" target="_blank">Read the weekly Doc</a> · '
            f'<a href="{PUBLIC_LINKS["github"]}" target="_blank">How it\'s built</a></p>',
            unsafe_allow_html=True,
        )
        if st.button("Got it, hide this", key="intro-ok", type="tertiary"):
            st.session_state["intro_dismissed"] = True
            st.rerun()


current_page.run()
