"""How it works: what this is, how a weekly run happens, and the recent runs."""
from pathlib import Path

import pandas as pd
import streamlit as st

from dashboard.config import PUBLIC_LINKS
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import week_range_label

DEMO_VIDEO = Path(__file__).resolve().parents[2] / "docs" / "demo" / "demo.mp4"

FILTER_REASONS = {
    "too_short": "Fewer than 5 words",
    "has_emoji": "Emoji-only or emoji-heavy",
    "hindi_language": "Mostly Hindi script (not supported yet)",
}


def render(db: ReadOnlyDB, iso_week: str):
    st.title("How it works")
    st.markdown(
        "**What users say about Groww, every week, in one page.** Every Monday an AI agent reads the past "
        "week's App Store and Play Store reviews, groups them into themes, finds the top pain points and "
        "writes a one-page pulse: what people talk about most, what they said, and three things to do next. "
        "The pulse goes to a Google Doc and a Gmail draft through an MCP server; this dashboard is for the "
        "deeper questions."
    )
    if DEMO_VIDEO.exists():
        st.video(str(DEMO_VIDEO))
        st.caption("A one-minute tour, from a product manager's point of view.")
    c1, c2, c3 = st.columns(3)
    c1.link_button("Read the weekly pulse Doc", PUBLIC_LINKS["pulse_doc"], icon=":material/description:", width="stretch")
    c2.link_button("Agent on GitHub", PUBLIC_LINKS["github"], icon=":material/code:", width="stretch")
    c3.link_button("MCP server on GitHub", PUBLIC_LINKS["mcp_server"], icon=":material/dns:", width="stretch")

    st.markdown("## One weekly run")
    st.markdown(
        "1. **Collect**: fetch new reviews from both stores (a GitHub Action, Mondays 06:00 UTC).\n"
        "2. **Clean**: drop reviews under 5 words, emoji-only and Hindi-script text; remove names, account "
        "numbers and phone numbers before anything is stored or sent to the LLM.\n"
        "3. **Group into themes**: keyword rules first; an LLM (Claude Sonnet 5.5) labels what's left. "
        "Themes are fitted over 12 weeks so their names stay stable; each review is labelled by the LLM once and "
        "the label reused.\n"
        "4. **Rank**: this week's themes by how much users talked about them, with their praise and complaints. "
        "The biggest complaint theme and any spike (complaints 1.5× their usual week) always make the top 3.\n"
        "5. **Find pain points**: an LLM groups this week's complaints into specific problems; code counts the "
        "reviews behind each and keeps the top 3.\n"
        "6. **Write**: an LLM drafts a one-line story, one action per pain point and what users praise or ask "
        "about, in at most 250 words; quotes are picked "
        "by code and checked word for word against the reviews.\n"
        "7. **Publish**: a Google Workspace MCP server, started inside the job and reachable only on localhost, "
        "adds the pulse to the Doc and creates a Gmail draft. It can't send email or touch other Docs.\n"
        "8. **Refresh** this dashboard from a cleaned copy of the data."
    )

    st.markdown("## Recent runs")
    runs = db.query(
        """SELECT r.iso_week, r.status, r.stage, r.timestamp
           FROM runs r JOIN v_canonical_run cr ON cr.run_id = r.run_id
           ORDER BY r.iso_week DESC LIMIT 12"""
    )
    if runs:
        st.dataframe(
            pd.DataFrame([{
                "Week": week_range_label(r["iso_week"]),
                "Result": "Completed" if r["status"] == "completed" else r["status"].title(),
                "Finished": str(r["timestamp"])[:16].replace("T", " ") + " UTC",
            } for r in runs]),
            hide_index=True, width="stretch",
        )
