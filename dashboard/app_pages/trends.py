"""Trends: is it getting better or worse, which themes are moving, and did a release cause it?"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import html

from dashboard import nav
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import (
    complaint_level, pulse_note, versions_in_use, theme_complaints_by_week, theme_palette, top_themes_by_week, version_reports, version_weekly,
    usual_complaint_share, week_options, week_range_label, week_short, weekly_overview,
)
from dashboard.ui import PLOTLY_CONFIG, SERIES, style_fig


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
    usual = None
    if len(last):
        latest_week, b = last["iso_week"].iloc[-1], last["complaint_share"].iloc[-1]
        note = pulse_note(db, latest_week)
        usual = (note.usual_complaint_share if note and note.usual_complaint_share is not None
                 else usual_complaint_share(db, latest_week))
    if usual is not None:
        # Same rule as the pulse: compared with the usual level, beyond chance only
        level = complaint_level(b, usual, int(last["reviews"].iloc[-1]))
        verb = {"usual": "at their usual level", "above": "above their usual level",
                "below": "below their usual level"}.get(level, "")
        st.markdown(f"## Complaints {verb}: {b:.0%} of reviews in the latest week, usually {usual:.0%}")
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

    # 3. Themes over time
    st.markdown("## Themes over time")
    complete = set(df.loc[df["complete"], "iso_week"]) & set(week_options(db))
    tab_top, tab_lines = st.tabs(["Top 3 each week", "Compare themes"])
    with tab_top:
        _top3_table(db, sorted((w for w in complete), reverse=True))
    with tab_lines:
        _theme_lines(db, df, complete, iso_week)

    # 4. Releases
    _releases(db, iso_week, set(df.loc[df["complete"], "iso_week"]))


def _top3_table(db: ReadOnlyDB, weeks):
    """Week | #1 | #2 | #3, newest first. Uses each week's pulse when it has the
    current format (so spikes and the biggest pain are marked), else counts."""
    if not weeks:
        st.caption("No complete weeks yet.")
        return
    counted = top_themes_by_week(db, weeks)
    rows_html = []
    for w in weeks:
        note = pulse_note(db, w)
        if note and note.pain_points and note.pain_points[0].praise is not None:
            cells = [(p.theme, p.reviews, p.status == "spike", p.biggest_pain) for p in note.pain_points]
        else:
            cells = [(r["theme"], r["reviews"], False, False) for r in counted.get(w, [])]
        rows_html.append((w, cells))
    colors = theme_palette(db)
    colors.update({c[0]: "#A5A39E" for _, cells in rows_html for c in cells if c[0] not in colors})
    head = "".join(f"<th>{h}</th>" for h in ["Week", "#1", "#2", "#3"])
    body = ""
    for w, cells in rows_html:
        tds = "".join(_cell(c, colors) for c in (cells + [None] * 3)[:3])
        body += f'<tr><td style="white-space:nowrap">{week_range_label(w)}</td>{tds}</tr>'
    st.markdown(
        f'<div style="max-height:420px;overflow-y:auto"><table class="plain-table"><thead><tr>{head}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>",
        unsafe_allow_html=True,
    )
    st.caption("The themes users talked about most each week, with that week's review count. "
               "General \"great app\" or \"worst app\" reviews aren't a theme. Weeks without full Play Store "
               "collection are left out.")


def _cell(c, colors) -> str:
    if not c:
        return "<td></td>"
    theme, n, spike, pain = c
    pills = ('<span class="pill pill-spike">Spike</span>' if spike else "") + \
            ('<span class="pill pill-spike">Most complaints</span>' if pain else "")
    return (f'<td><span style="color:{colors[theme]}">●</span> {html.escape(theme)} '
            f'<span class="muted">{n}</span> {pills}</td>')


def _theme_lines(db: ReadOnlyDB, df, complete, iso_week):
    tw = pd.DataFrame([r for r in theme_complaints_by_week(db) if r["iso_week"] <= iso_week])
    if tw.empty:
        st.caption("No themed weeks yet.")
        return
    # Only weeks with complete collection AND a finished run have theme counts;
    # anything else is a gap, never a zero.
    tw = tw[tw["iso_week"].isin(complete)]
    c1, c2 = st.columns([3, 1])
    measure = c2.segmented_control("Count", ["Reviews", "Complaints"], default="Reviews", key="tr_measure")
    col = "complaints" if measure == "Complaints" else "reviews"
    recent = sorted(complete)[-4:]
    ranking = tw[tw["iso_week"].isin(recent)].groupby("theme")[col].sum().sort_values(ascending=False)
    all_themes = list(ranking.index) + sorted(set(tw["theme"]) - set(ranking.index))
    picked = c1.multiselect("Themes", all_themes, default=all_themes[:4],
                            help="Defaults to the four biggest themes in the last four complete weeks.")
    colors = theme_palette(db)
    shown = df["iso_week"].tolist()  # the same weeks as the charts above
    fig = go.Figure()
    for t in picked:
        series = tw[tw["theme"] == t].set_index("iso_week")[col]
        y = [int(series.get(w, 0)) if w in complete else None for w in shown]
        _line(fig, shown, y, t, colors[t], f"{t}: %{{y}} {col}<extra></extra>")
    style_fig(fig, height=320, y_title=f"{measure} per week")
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    st.caption("Each theme keeps the same colour on every chart. Hover a week to compare themes.")


def _releases(db: ReadOnlyDB, iso_week: str, complete: set):
    reports = version_reports(db, iso_week, weeks=complete)
    if not reports:
        st.markdown("## App releases")
        st.caption("Not enough reviews per app version yet (a version needs at least 30).")
        return
    # Lead with the versions people use now (reviewed in the last 4 counted weeks);
    # a finding about an old release is history, not this week's news
    recent = sorted(w for w in complete if w <= iso_week)[-4:]
    in_use = versions_in_use(reports, recent)
    worse_now = [r for r in in_use if r.verdict == "Worse"]
    worse_before = [r for r in reports if r.verdict == "Worse" and r not in in_use]
    if worse_now:
        r = worse_now[0]
        about = f", mostly about {r.stands_out}" if r.stands_out else ""
        st.markdown(f"## Version {r.version} draws more complaints than other versions in the same weeks "
                    f"({r.complaint_share:.0%} against {r.others_complaint_share:.0%}){about}")
    elif in_use:
        newest = in_use[0]
        better = [r.version for r in in_use if r.verdict == "Better"]
        tail = f"; {', '.join(better)} drew fewer" if better else ""
        st.markdown(f"## No version in use stands out: the newest, {newest.version}, draws complaints at about "
                    f"the same rate as the others{tail}")
    else:
        st.markdown("## No version stands out: complaints are similar across versions")
    if worse_before:
        r = worse_before[0]
        st.markdown(f'<p class="muted">Earlier: {r.version} (first seen {week_range_label(r.first_week)}) drew '
                    f'more complaints than other versions in its weeks ({r.complaint_share:.0%} against '
                    f'{r.others_complaint_share:.0%}); it is no longer in use.</p>', unsafe_allow_html=True)
    worse = worse_now or worse_before
    st.markdown('<p class="muted">Did a release cause it? Each version is compared with the other versions '
                'people were reviewing in the same weeks, so a busy market week isn\'t blamed on a release.</p>',
                unsafe_allow_html=True)
    table = [{
        "Version": r.version,
        "First seen": week_range_label(r.first_week),
        "Reviews": r.reviews,
        "Reached": f"{r.peak_share:.0%} of reviews" if r.peak_share is not None else "–",
        "Now": f"{r.latest_share:.0%}" if r.latest_share else "–",
        "Complaints": f"{r.complaint_share:.0%} vs {r.others_complaint_share:.0%}" if r.others_complaint_share is not None else f"{r.complaint_share:.0%}",
        "Rating": (f"{r.avg_rating:.1f}★ vs {r.others_avg_rating:.1f}★"
                   if r.avg_rating is not None and r.others_avg_rating is not None else "–"),
        "Complaints stand out about": f"{r.stands_out} ({r.stands_out_ratio:.1f}×)" if r.stands_out else "–",
        "Verdict": {"Worse": "🔺 Worse", "Better": "▾ Better", "Same": "• Same"}.get(r.verdict, r.verdict),
    } for r in reports]
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("Counted only in weeks where the Play Store was fully collected. "
               "“vs” is the other versions in the same weeks. Worse or Better means the gap in complaint share is "
               "bigger than chance would explain (about 2 standard errors). “Stand out about” is a theme whose share "
               "of this version's complaints is at least 1.5× its share elsewhere. “Reached” is the largest share of a "
               "week's reviews that came from this version, a sign of how far its rollout got (a new version with "
               "a small share is usually still rolling out). “Now” is its share of reviews in the latest week.")

    st.markdown("### Look at one version")
    c1, c2 = st.columns([2, 1])
    ver = c1.selectbox("Version", [r.version for r in reports], key="tr_version",
                       index=[r.version for r in reports].index(worse[0].version) if worse_now else 0)
    weekly = version_weekly(db, ver, iso_week)
    if weekly:
        fig = go.Figure()
        wk = [x["iso_week"] for x in weekly]
        _line(fig, wk, [x["share"] for x in weekly], f"{ver}", SERIES[1],
              f"%{{customdata}}<br>{ver}: %{{y:.0%}} complaints<extra></extra>")
        _line(fig, wk, [x["others_share"] for x in weekly], "Other versions", "#A5A39E",
              "%{customdata}<br>Other versions: %{y:.0%} complaints<extra></extra>")
        style_fig(fig, height=240, percent=True, y_title="Share of reviews that are complaints")
        st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    with c2:
        st.write("")
        if st.button("Read this version's reviews →", type="tertiary", key="tr_ver_reviews"):
            nav.go("reviews", reviews_version=ver, reviews_scope="all", reviews_kind="Complaints (1–3★)")
