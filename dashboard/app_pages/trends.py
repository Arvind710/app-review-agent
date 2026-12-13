"""Trends: is it getting better or worse, which themes are moving, and did a release cause it?"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.db import ReadOnlyDB
from dashboard.metrics import Metrics
from dashboard.pulse_data import theme_complaints_by_week, week_options, week_range_label, week_short, weekly_overview
from dashboard.ui import PLOTLY_CONFIG, SERIES, render_guarded, style_fig, theme_colors


def _line(fig, weeks, y, name, color, hover):
    """x shows the week's Monday ('7 Dec'); hover shows the full week ('7–13 Dec 2026')."""
    fig.add_trace(go.Scatter(
        x=[week_short(w) for w in weeks], y=y, customdata=[week_range_label(w) for w in weeks],
        name=name, mode="lines+markers", connectgaps=False,
        line=dict(color=color, width=2), marker=dict(size=7, color=color, line=dict(color="#FFFFFF", width=2)),
        hovertemplate=hover,
    ))


def render(db: ReadOnlyDB, iso_week: str):
    st.title("Trends")
    st.markdown('<p class="muted">Is it getting better or worse, and which themes are moving?</p>',
                unsafe_allow_html=True)

    rows = [r for r in weekly_overview(db) if r["iso_week"] <= iso_week][-20:]
    if not rows:
        st.info("No weekly data yet.")
        return
    df = pd.DataFrame(rows)
    # Incomplete weeks become gaps rather than misleading dips
    df.loc[~df["complete"], ["complaint_share", "avg_rating"]] = None
    n_gaps = int((~df["complete"]).sum())

    # 1. Complaint share
    last = df.dropna(subset=["complaint_share"])
    if len(last) >= 2:
        a, b = last["complaint_share"].iloc[-2], last["complaint_share"].iloc[-1]
        verb = "rose" if b > a + 0.01 else "fell" if b < a - 0.01 else "held steady"
        st.markdown(f"## Complaints {verb}: {b:.0%} of reviews in the latest week, against {a:.0%} the week before")
    else:
        st.markdown("## Share of reviews that are complaints")
    fig = go.Figure()
    _line(fig, df["iso_week"], df["complaint_share"], "Complaints (1–3★)", SERIES[0],
          "%{customdata}<br>%{y:.0%} of reviews were complaints<extra></extra>")
    style_fig(fig, percent=True, y_title="Share of reviews")
    fig.update_layout(showlegend=False)
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)

    # 2. Average rating (its own chart: never two y-scales on one chart)
    st.markdown("## Average rating")
    fig = go.Figure()
    _line(fig, df["iso_week"], df["avg_rating"], "Average rating", SERIES[0], "%{customdata}<br>%{y:.2f} ★<extra></extra>")
    style_fig(fig, height=220, y_title="Stars")
    fig.update_yaxes(range=[1, 5], rangemode=None)
    fig.update_layout(showlegend=False)
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    if n_gaps:
        st.caption(f"Gaps: {n_gaps} week{'s' if n_gaps > 1 else ''} where Play Store reviews weren't collected. "
                   "Their numbers aren't comparable with full weeks, so they're left out.")

    # 3. Complaints by theme
    st.markdown("## Complaints by theme")
    tw = pd.DataFrame([r for r in theme_complaints_by_week(db) if r["iso_week"] <= iso_week])
    if tw.empty:
        st.caption("No themed weeks yet.")
    else:
        # Only weeks with complete collection AND a finished run have theme counts;
        # anything else is a gap, never a zero.
        complete = set(df.loc[df["complete"], "iso_week"]) & set(week_options(db))
        tw = tw[tw["iso_week"].isin(complete)]
        recent = sorted(complete)[-4:]
        ranking = (tw[tw["iso_week"].isin(recent)].groupby("theme")["complaints"].sum()
                   .sort_values(ascending=False))
        all_themes = list(ranking.index) + sorted(set(tw["theme"]) - set(ranking.index))
        picked = st.multiselect("Themes", all_themes, default=all_themes[:4],
                                help="Defaults to the four themes with the most complaints in the last four complete weeks.")
        colors = theme_colors(all_themes)
        shown = df["iso_week"].tolist()  # the same weeks as the charts above
        fig = go.Figure()
        for t in picked:
            s = tw[tw["theme"] == t].set_index("iso_week")["complaints"]
            y = [int(s.get(w, 0)) if w in complete else None for w in shown]
            _line(fig, shown, y, t, colors[t], f"{t}: %{{y}} complaints<extra></extra>")
        style_fig(fig, height=320, y_title="Complaints per week")
        st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
        st.caption("Each theme keeps the same colour on every chart. Hover a week to compare themes.")

    # 4. Releases
    st.markdown("## App releases")
    _releases(db, iso_week)


def _releases(db: ReadOnlyDB, iso_week: str):
    metrics = Metrics(db)
    versions = [v for v in metrics.get_versions(iso_week) if v["n"] >= 20]
    if not versions:
        st.caption("Not enough reviews per app version yet (a version needs at least 20).")
        return
    table = []
    for v in versions[:8]:
        ver = v["version"]
        table.append({
            "Version": ver,
            "First seen": week_range_label(v["first_seen"]) if v.get("first_seen") else "",
            "Reviews": v["n"],
            "Rating this week": render_guarded(metrics.m14_version_rating(ver, iso_week), lambda x: f"{x:.1f} ★"),
            "Verdict": render_guarded(metrics.m15_release_verdict(ver, iso_week), lambda x: str(x).title()),
        })
    for row in table:  # "Unrated" here just means no reviews of that version this week
        for k in ("Rating this week", "Verdict"):
            if row[k] in ("Unrated", "N/A"):
                row[k] = "–"
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("Rating needs at least 20 reviews of that version in the week. The verdict compares a version "
               "with the 4 weeks before it shipped. A dash means too few reviews of that version this week to judge.")
