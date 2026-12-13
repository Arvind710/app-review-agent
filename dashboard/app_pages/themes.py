import pandas as pd
import streamlit as st

from dashboard.config import UNTHEMED_LABELS
from dashboard.db import ReadOnlyDB
from dashboard.metrics import Metrics


def render(db: ReadOnlyDB, iso_week: str):
    st.header(f"Themes explorer: {iso_week}")
    metrics = Metrics(db)

    themes = db.query(
        "SELECT DISTINCT theme_id, label FROM v_theme_week WHERE iso_week = ?", [iso_week]
    )
    if not themes:
        st.info("No themes found for this week.")
        return

    theme_data = []
    for t in themes:
        tid = t["theme_id"]
        m11 = metrics.m11_theme_priority(tid, iso_week)
        share_val = metrics.m08_theme_share(tid, iso_week)
        sev_val = metrics.m09_theme_severity(tid, iso_week)
        theme_data.append(
            {
                "id": tid,
                "label": t["label"],
                "unthemed": t["label"] in UNTHEMED_LABELS,
                "priority": m11.value if m11 and m11.value else 0,
                "share": share_val.value if share_val and share_val.value else 0,
                "severity": sev_val.value if sev_val and sev_val.value else 0,
            }
        )
    # Real themes by priority; the unthemed residue last, marked as such.
    theme_data.sort(key=lambda x: (x["unthemed"], -x["priority"]))

    col1, col2 = st.columns([1, 3])

    def _option_label(i: int) -> str:
        t = theme_data[i]
        suffix = " — residue, not a theme" if t["unthemed"] else ""
        return f"{t['label']} ({t['share']:.1f}%){suffix}"

    with col1:
        st.subheader("Themes")
        selected_idx = st.radio(
            "Select a theme:",
            range(len(theme_data)),
            format_func=_option_label,
        )
    selected_theme = theme_data[selected_idx] if selected_idx is not None else None

    with col2:
        if not selected_theme:
            return
        tid = selected_theme["id"]
        st.subheader(f"Detail: {selected_theme['label']}")
        if selected_theme["unthemed"]:
            st.info(
                "These reviews matched no theme (mostly very short, vague, or "
                "Hinglish text). They are excluded from priority ranking and "
                "alerts; scores below are shown for reference only."
            )

        # Share & severity trend (M-08 / M-09)
        st.write("**Share & severity trend (M-08 & M-09)**")
        history = metrics.get_theme_trend_history(tid, iso_week)
        if len(history) > 1:
            df_hist = pd.DataFrame(history).set_index("week")
            trend_col1, trend_col2 = st.columns(2)
            with trend_col1:
                st.caption("Share of weekly volume (%)")
                st.line_chart(df_hist["share"], height=200)
            with trend_col2:
                st.caption("Severity (0–1)")
                st.line_chart(df_hist["severity"], height=200)
        else:
            st.info("Not enough history to plot a trend yet.")

        # Rating distribution of this theme's members
        st.write("**Member rating distribution**")
        dist_rows = db.query(
            """
            SELECT r.rating, COUNT(*) AS cnt
            FROM v_theme_week tw
            JOIN reviews r ON tw.review_id = r.review_id
            WHERE tw.theme_id = ? AND tw.iso_week = ? AND r.rating IS NOT NULL
            GROUP BY r.rating
            """,
            [tid, iso_week],
        )
        if dist_rows:
            counts = {f"{s}★": 0 for s in range(1, 6)}
            for row in dist_rows:
                counts[f"{row['rating']}★"] = row["cnt"]
            st.bar_chart(pd.Series(counts, name="Reviews"), height=200)
        else:
            st.info("No rated members this week.")

        # Resolve the canonical id once: lineage and linked actions both
        # span the theme's whole cross-week family, not just this week's row.
        canon_row = db.one(
            "SELECT canonical_theme_id FROM theme_lineage WHERE theme_id = ?", [tid]
        )
        canonical_id = canon_row["canonical_theme_id"] if canon_row else tid

        # Lineage history
        st.write("**Lineage history**")
        lineage = db.query(
            """
            SELECT ru.iso_week AS week, tl.label, tl.match_method,
                   tl.match_score, tl.first_seen_week, tl.ambiguous
            FROM theme_lineage tl
            LEFT JOIN themes th ON th.theme_id = tl.theme_id
            LEFT JOIN runs ru ON ru.run_id = th.run_id
            WHERE tl.canonical_theme_id = ?
            ORDER BY ru.iso_week
            """,
            [canonical_id],
        )
        if lineage:
            st.dataframe(pd.DataFrame([dict(row) for row in lineage]), width="stretch", hide_index=True)
        else:
            st.caption("No lineage data recorded for this theme.")

        # Linked actions (actions may reference any weekly id in the family)
        st.write("**Linked actions**")
        actions = db.query(
            """
            SELECT action_id, iso_week, text, status, created_at FROM actions
            WHERE canonical_theme_id = ?
               OR canonical_theme_id IN (
                    SELECT theme_id FROM theme_lineage WHERE canonical_theme_id = ?
               )
            """,
            [canonical_id, canonical_id],
        )
        if actions:
            st.dataframe(pd.DataFrame([dict(a) for a in actions]), width="stretch", hide_index=True)
        else:
            st.caption("No actions linked.")

        # Member reviews table
        st.write("**Member reviews**")
        reviews = db.query(
            """SELECT r.review_id, r.rating, r.title, r.text
               FROM theme_assignments ta
               JOIN reviews r ON ta.review_id = r.review_id
               WHERE ta.theme_id = ? AND r.iso_week = ? LIMIT 50""",
            [tid, iso_week],
        )
        if reviews:
            st.dataframe(pd.DataFrame([dict(r) for r in reviews]), width="stretch", hide_index=True)
        else:
            st.caption("No reviews found.")
