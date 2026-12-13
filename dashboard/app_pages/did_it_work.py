"""Problem tracker: are the problems the pulse flagged going away?

For the PM (what to keep pushing on) and leadership (are things improving).
One card per flagged problem, worst first; every individual suggestion is in
the list at the bottom."""
import datetime
import html
import uuid

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import nav
from dashboard.db import GuardedWriter, ReadOnlyDB
from dashboard.pulse_data import (
    coverage_by_week, recommended_actions, theme_complaints_by_week, tracked_problems, week_options,
    week_range_label, week_short, week_span, weekly_overview,
)
from dashboard.ui import CRITICAL, PLOTLY_CONFIG, SERIES, editable, style_fig

STATUSES = ["proposed", "accepted", "in_progress", "done", "dropped"]  # the actions table allows these
PILL = {
    "Getting worse": '<span class="pill pill-spike">▲ Getting worse</span>',
    "Unchanged": '<span class="pill">● Unchanged</span>',
    "Improving": '<span class="pill pill-below">▼ Improving</span>',
    "Too early to tell": '<span class="pill">◦ Too early to tell</span>',
}


def _short(w: str) -> str:
    return week_short(w)


def _spark(t, weeks, complete):
    """Complaints per 100 reviews, every comparable week; flagged weeks marked."""
    fig = go.Figure()
    x = [week_short(w) for w in weeks]
    y = [t.per_week.get(w) if w in complete else None for w in weeks]
    fig.add_trace(go.Scatter(x=x, y=y, mode="lines+markers", connectgaps=False, line=dict(color=SERIES[0], width=2),
                             marker=dict(size=4, color=SERIES[0]),
                             customdata=[week_range_label(w) for w in weeks],
                             hovertemplate="%{customdata}<br>%{y:.0f} complaints per 100 reviews<extra></extra>"))
    fw = [w for w in t.flagged_weeks if w in complete]
    fig.add_trace(go.Scatter(x=[week_short(w) for w in fw], y=[t.per_week.get(w) for w in fw], mode="markers",
                             marker=dict(size=9, color=CRITICAL, line=dict(color="#FFFFFF", width=2)),
                             customdata=[week_range_label(w) for w in fw],
                             hovertemplate="%{customdata}<br>Flagged by the pulse<extra></extra>"))
    style_fig(fig, height=150, y_title="")
    fig.update_layout(showlegend=False, margin=dict(l=4, r=4, t=4, b=4))
    fig.update_yaxes(rangemode="tozero", nticks=3)
    if x:
        fig.update_xaxes(tickvals=[x[0], x[-1]], tickangle=0)
    return fig


def render(db: ReadOnlyDB, iso_week: str):
    st.title("Problem tracker")
    st.markdown(
        '<p class="muted">Are the problems the pulse flagged going away? Each card is one problem: how often it was '
        'flagged, how its complaints moved since, and the latest suggestion.</p>',
        unsafe_allow_html=True)

    cov = coverage_by_week(db)
    complete = {w for w, c in cov.items() if c.complete} & set(week_options(db))
    week_reviews = {r["iso_week"]: r["reviews"] for r in weekly_overview(db)}
    series = {}
    for r in theme_complaints_by_week(db):
        series.setdefault(r["theme"], {})[r["iso_week"]] = r["complaints"]
    actions = [a for a in recommended_actions(db) if a["iso_week"] <= iso_week]
    if not actions:
        st.info("No suggestions yet.", icon=":material/info:")
        return
    problems = tracked_problems(actions, series, week_reviews, complete, iso_week)
    # Themes renamed since (no reviews under this name in any comparable week) get no card
    orphans = [t.theme for t in problems if not any(t.per_week.values())]
    problems = [t for t in problems if t.theme not in orphans]

    counts = {v: sum(t.verdict == v for t in problems) for v in ("Improving", "Unchanged", "Getting worse")}
    early = sum(t.verdict == "Too early to tell" for t in problems)
    first = week_range_label(min(a["iso_week"] for a in actions)).split(" – ")[0]
    parts = [f"{counts['Improving']} improving", f"{counts['Unchanged']} unchanged",
             f"{counts['Getting worse']} getting worse"] + ([f"{early} too early to tell"] if early else [])
    st.markdown(f"### Since {first}, the pulse flagged {len(problems)} problems: {', '.join(parts)}.")
    attention = [t for t in problems if t.needs_attention]
    if attention:
        st.markdown(f"**Needs attention:** {', '.join(t.theme for t in attention)}: still flagged this week "
                    "and not improving.")
    if not editable():
        st.caption("This public demo can't know whether Groww acted on a suggestion, so it follows every flagged "
                   "problem. In a team's own copy the PM marks what was done.")

    weeks = week_span(min(complete), max(w for w in complete if w <= iso_week)) if complete else []
    for i, t in enumerate(problems):
        key = f"callout-spike-dw{i}" if t.needs_attention else f"callout-dw{i}"
        with st.container(key=key):
            c1, c2 = st.columns([1.35, 1])
            with c1:
                attn = '<span class="pill pill-spike">Needs attention</span>' if t.needs_attention else ""
                st.markdown(f"**{html.escape(t.theme)}** {PILL[t.verdict]}{attn}", unsafe_allow_html=True)
                fw = t.flagged_weeks
                when = (f"Flagged in {len(fw)} of {t.weeks_seen} weeks since {_short(fw[0])}"
                        if len(fw) > 1 else f"Flagged once, {week_range_label(fw[0])}")
                st.markdown(f'<p class="muted" style="margin:0">{when}'
                            f'{" · still flagged this week" if t.still_flagged else ""}</p>', unsafe_allow_html=True)
                if t.verdict != "Too early to tell" and t.before is not None and t.recent is not None:
                    st.markdown(f"Complaints per 100 reviews: **{t.before:.0f}** before it was first flagged → "
                                f"**{t.recent:.0f}** in the last 4 weeks")
                if t.latest_action:
                    st.markdown(f"**Latest suggestion:** {t.latest_action}")
                if st.button("Read the complaints →", key=f"dw-read-{i}", type="tertiary"):
                    nav.go("reviews", reviews_theme=t.theme, reviews_kind="Complaints (1–3★)", reviews_scope="all")
            with c2:
                if t.per_week:
                    st.plotly_chart(_spark(t, weeks, complete), width="stretch", config=PLOTLY_CONFIG,
                                    key=f"dw-spark-{i}")
        st.write("")

    if orphans:
        st.caption(f"Not shown: {', '.join(orphans)}, flagged under theme names the agent no longer uses.")

    with st.expander("How the verdict works"):
        st.markdown(
            "- A theme counts as a **flagged problem** in a week when the pulse put it in its top 3 as the biggest "
            "pain, a spike, or with more complaints than praise.\n"
            "- Complaints are counted **per 100 reviews** that week, so a busy week (a market event, a new feature) "
            "doesn't look like a worsening theme.\n"
            "- The verdict compares the 4 comparable weeks up to the first flag with the latest 4: **Improving** is "
            "at least 20% lower, **Getting worse** at least 20% higher, otherwise **Unchanged**. It needs 4 "
            "comparable weeks after the first flag.\n"
            "- **Needs attention**: still flagged in the latest pulse and not improving.\n"
            "- Weeks without full Play Store collection are left out of every number (gaps in the small charts)."
        )

    with st.expander(f"Every suggestion, week by week ({len(actions)})"):
        q = st.text_input("Filter", placeholder="Filter by theme or words", key="dw_filter",
                          label_visibility="collapsed")
        st.markdown(_suggestion_list(actions, q), unsafe_allow_html=True)

    if editable():
        show = pd.DataFrame(actions).sort_values("iso_week", ascending=False)
        show["week"] = [week_range_label(w) for w in show["iso_week"]]
        _status_editor(db, show.reset_index(drop=True))


def _suggestion_list(actions: list, q: str = "") -> str:
    """Every suggestion as a list grouped by week, newest first: easier to read
    than a table whose long sentences get cut off."""
    q = q.strip().lower()
    by_week: dict = {}
    for a in actions:
        text = f"{a['theme']} {a.get('problem') or ''} {a['action']}".lower()
        if not q or q in text:
            by_week.setdefault(a["iso_week"], []).append(a)
    if not by_week:
        return '<p class="muted">No suggestion matches.</p>'
    out = []
    for w in sorted(by_week, reverse=True):
        items = []
        for a in by_week[w]:
            problem = a.get("problem")
            head = (f"<b>{html.escape(problem)}</b> · {html.escape(a['theme'])}" if problem
                    else f"<b>{html.escape(a['theme'])}</b>")
            items.append(f"<li>{head}<br>{html.escape(a['action'])}</li>")
        out.append(f'<p style="margin:0.9rem 0 0.2rem"><b>{week_range_label(w)}</b></p>'
                   f'<ul style="margin-top:0">{"".join(items)}</ul>')
    return "".join(out)


def _tracked(db: ReadOnlyDB) -> dict:
    rows = db.query("SELECT iso_week, text, status FROM actions")
    return {(x["iso_week"], x["text"]): dict(x) for x in rows}


def _status_editor(db: ReadOnlyDB, show: pd.DataFrame):
    """Private copy only: mark what the team did with a suggestion."""
    st.markdown("## Mark a suggestion")
    with st.form("mark"):
        i = st.selectbox("Suggestion", list(range(len(show))),
                         format_func=lambda k: f"{show.iloc[k]['week']} · {show.iloc[k]['theme']}")
        status = st.selectbox("Status", STATUSES)
        if st.form_submit_button("Save"):
            r = show.iloc[i]
            now = datetime.datetime.utcnow().isoformat()
            run = db.one("SELECT run_id FROM v_canonical_run WHERE iso_week = ?", [r["iso_week"]])
            with GuardedWriter(db.db_path, scope="ui") as w:
                w.execute("DELETE FROM actions WHERE iso_week = ? AND text = ?", [r["iso_week"], r["theme"]])
                w.execute(
                    "INSERT INTO actions (action_id, iso_week, run_id, canonical_theme_id, text, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, '-', ?, ?, ?, ?)",
                    [str(uuid.uuid4()), r["iso_week"], run["run_id"] if run else None, r["theme"], status, now, now])
            st.success("Saved.")
            st.rerun()
