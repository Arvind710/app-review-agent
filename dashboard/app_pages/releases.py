import pandas as pd
import streamlit as st

from dashboard.db import ReadOnlyDB
from dashboard.metrics import Metrics
from dashboard.ui import render_guarded


def render(db: ReadOnlyDB, iso_week: str):
    st.header(f"Releases & impact: {iso_week}")
    metrics = Metrics(db)

    # 1. Version table
    st.subheader("Recent versions")
    versions = metrics.get_versions(iso_week)
    if not versions:
        st.info("No app versions recorded yet.")
        return

    # Old installs keep trickling in reviews, producing a long tail of
    # versions with a handful of reviews each — hide those from the table.
    MIN_REVIEWS = 5
    shown = [v for v in versions if v["n"] >= MIN_REVIEWS] or versions
    hidden_count = len(versions) - len(shown)

    table_data = []
    for v in shown:
        ver = v["version"]
        m14 = metrics.m14_version_rating(ver, iso_week)
        m15 = metrics.m15_release_verdict(ver, iso_week)
        table_data.append(
            {
                "Version": ver,
                "First seen": v["first_seen"],
                "Reviews (all weeks)": v["n"],
                "Coverage": metrics.version_source_coverage(ver, iso_week),
                "Rating (this week)": render_guarded(m14, lambda x: f"★{x:.1f}"),
                "Verdict": render_guarded(m15, lambda x: str(x).title()),
            }
        )
    st.dataframe(table_data, width="stretch", hide_index=True)
    caption = (
        "Rating needs ≥ 20 rated reviews for the version in the selected week; "
        "the verdict additionally needs 4 weeks of pre-release baseline data."
    )
    if hidden_count:
        caption += f" {hidden_count} long-tail versions with < {MIN_REVIEWS} reviews are hidden."
    st.caption(caption)

    # 2. Selected version details
    st.markdown("---")
    st.subheader("Version details")
    selected_ver = st.selectbox("Select version", [v["version"] for v in shown])
    if not selected_ver:
        return

    col1, col2 = st.columns(2)
    with col1:
        st.write("**Cohort trend (M-18)**")
        st.caption(
            "Average rating of this version's reviews, week by week since "
            "release (only weeks with ≥ 20 rated reviews are plotted). A "
            "falling line means reception worsened after rollout."
        )
        m18 = metrics.m18_version_cohort(selected_ver, iso_week)
        if m18 and m18.value:
            st.line_chart(pd.DataFrame(m18.value).set_index("week"), height=220)
        else:
            st.info("Not enough rated reviews per week (needs N ≥ 20) to plot a cohort trend.")

        st.write("**Uptake (M-17)**")
        m17 = metrics.m17_version_uptake(selected_ver, iso_week)
        st.metric(
            "Adoption",
            render_guarded(m17, lambda x: f"{x:.1f}%"),
            help="Share of this week's reviews that come from this version — "
            "a proxy for how far the rollout has reached. Low % on a new "
            "version usually just means a staged rollout, not low interest.",
            border=True,
        )

    with col2:
        st.write("**Diverging drivers (M-16)**")
        st.caption(
            "How this version's theme mix differs from the week overall. A "
            "positive bar means the theme is over-represented among this "
            "version's reviews — a likely driver of its rating difference."
        )
        m16 = metrics.m16_version_diverging(selected_ver, iso_week)
        if m16 and m16.value:
            df_diverge = pd.DataFrame(m16.value)
            st.bar_chart(df_diverge.set_index("metric")["diff"], height=220)
        else:
            st.info("No theme diverges enough for this version (needs ≥ 5 themed reviews).")
