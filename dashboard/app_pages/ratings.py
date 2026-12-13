import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.db import ReadOnlyDB
from dashboard.metrics import Metrics
from dashboard.guards import GuardState
from dashboard.ui import measure_time


def render(db: ReadOnlyDB, iso_week: str):
    st.header(f"Ratings & volume: {iso_week}")
    metrics = Metrics(db)

    with measure_time("Ratings & Volume Page Render"):
        st.subheader("Overall trend")

        # M-01 / M-06 combo chart over the last 12 weeks with data
        history_rows = db.query(
            "SELECT iso_week FROM v_weekly_volume WHERE iso_week <= ? ORDER BY iso_week DESC LIMIT 12",
            [iso_week],
        )
        weeks = [r["iso_week"] for r in reversed(history_rows)]

        if not weeks:
            st.info("No volume history yet.")
        else:
            vols = []
            ratings = []
            for w in weeks:
                vols.append(metrics.m01_volume(w))
                r = metrics.m06_avg_rating(w)
                ratings.append(r.value if r.state == GuardState.OK else None)

            fig = go.Figure()
            fig.add_trace(go.Bar(x=weeks, y=vols, name="Volume", yaxis="y", marker_color="lightblue"))
            fig.add_trace(
                go.Scatter(
                    x=weeks, y=ratings, name="Avg rating", yaxis="y2",
                    mode="lines+markers", line=dict(color="orange", width=3),
                )
            )
            fig.update_layout(
                title="Volume and average rating (12 weeks)",
                yaxis=dict(title="Volume", side="left"),
                yaxis2=dict(title="Rating", side="right", overlaying="y", range=[1, 5]),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            )
            st.plotly_chart(fig, width="stretch")

        st.subheader("Star share")
        m07 = metrics.m07_star_share(iso_week)
        if m07.state == GuardState.OK:
            shares = m07.value
            cols = st.columns(5)
            for i, col in enumerate(cols):
                star = 5 - i
                col.metric(f"{star} stars", f"{shares.get(star, 0.0):.1f}%")
        else:
            st.warning("Star share data not available for this week.")

        st.subheader("Splits: source / storefront / locale")
        splits = db.query(
            """
            SELECT source, storefront, locale, COUNT(*) as volume, ROUND(AVG(rating), 2) as avg_rating
            FROM reviews
            WHERE iso_week = ? AND source IN ('app_store_in', 'play_store_in')
            GROUP BY source, storefront, locale
            ORDER BY volume DESC
            LIMIT 20
            """,
            [iso_week],
        )
        if splits:
            st.dataframe(pd.DataFrame([dict(s) for s in splits]), width="stretch", hide_index=True)
            st.caption("Reviewing locale drops? Check the Pipeline health page for Admission Filter (M-20) details.")
        else:
            st.info("No split data found for this week.")
