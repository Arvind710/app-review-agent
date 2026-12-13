"""Streamlit application shell (design §10.1, D1).

Entrypoint acts as a router: shared week selector in the sidebar, st.navigation
for pages. Each page module exposes render(db, iso_week).
"""
import os

# pyarrow's bundled mimalloc segfaults intermittently on macOS when Streamlit
# serializes dataframes across script-run threads; must be set before pyarrow
# is imported (streamlit imports it transitively).
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")

import streamlit as st

from dashboard.db import ReadOnlyDB
from dashboard.config import load_config
from dashboard.weeks import get_available_weeks
from dashboard.app_pages import pulse, themes, ratings, releases, voc, actions, ops

st.set_page_config(page_title="App Review Insights", layout="wide")

cfg = load_config()
db = ReadOnlyDB(cfg.db_path)

weeks = get_available_weeks(db)
if not weeks:
    st.error("No weeks available in database. Run pipeline first.")
    st.stop()


def _default_week() -> str:
    """Latest canonical week that actually has admitted reviews; else latest."""
    row = db.one(
        """
        SELECT cr.iso_week
        FROM v_canonical_run cr
        JOIN v_weekly_volume vv ON vv.iso_week = cr.iso_week
        WHERE vv.admitted_volume > 0
        ORDER BY cr.iso_week DESC
        LIMIT 1
        """
    )
    return row["iso_week"] if row else weeks[0]


# Week selection, kept in sync with the ?week= query param.
requested = st.query_params.get("week")
default_week = requested if requested in weeks else _default_week()

with st.sidebar:
    selected_week = st.selectbox("Week", weeks, index=weeks.index(default_week))
if st.query_params.get("week") != selected_week:
    st.query_params["week"] = selected_week


def _page(module, title: str, icon: str, url_path: str, default: bool = False):
    def _run():
        module.render(db, selected_week)

    _run.__name__ = url_path
    return st.Page(_run, title=title, icon=icon, url_path=url_path, default=default)


nav = st.navigation(
    [
        _page(pulse, "Pulse", ":material/monitor_heart:", "pulse", default=True),
        _page(themes, "Themes", ":material/category:", "themes"),
        _page(ratings, "Ratings & volume", ":material/star:", "ratings"),
        _page(releases, "Releases", ":material/rocket_launch:", "releases"),
        _page(voc, "Voice of customer", ":material/forum:", "voc"),
        _page(actions, "Actions", ":material/checklist:", "actions"),
        _page(ops, "Pipeline health", ":material/build:", "ops"),
    ]
)
nav.run()
