"""Did it work? Follows each recommended action: did that theme's complaints fall afterwards?"""
import datetime
import uuid

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.db import GuardedWriter, ReadOnlyDB
from dashboard.pulse_data import (
    before_after, coverage_by_week, recommended_actions, theme_complaints_by_week, week_options,
    week_range_label, week_short, week_span,
)
from dashboard.ui import MUTED, PLOTLY_CONFIG, SERIES, editable, style_fig

STATUSES = ["proposed", "accepted", "in_progress", "done", "dropped"]  # the actions table allows these


def _verdict(ba) -> str:
    if ba["before"] is None and ba["weeks_after"] == 0 and ba["weeks_before"] == 0:
        return "No history for this theme"
    if ba["weeks_after"] < 2 or ba["before"] is None:
        return "Too early to tell"
    c = ba["change"]
    if c is None:
        return "Too early to tell"
    if c <= -0.2:
        return f"Fell {abs(c):.0%}"
    if c >= 0.2:
        return f"Rose {c:.0%}"
    return "No clear change"


def render(db: ReadOnlyDB, iso_week: str):
    st.title("Did it work?")
    st.markdown(
        '<p class="muted">Every week the pulse suggests 3 actions. This page follows each theme afterwards: '
        'complaints per week in the 4 weeks before the suggestion against the 4 weeks after.</p>',
        unsafe_allow_html=True)

    cov = coverage_by_week(db)
    # Weeks that can be compared: complete collection and a finished run
    complete = {w for w, c in cov.items() if c.complete} & set(week_options(db))
    series = {}
    for r in theme_complaints_by_week(db):
        if r["iso_week"] in complete:
            series.setdefault(r["theme"], {})[r["iso_week"]] = r["complaints"]

    tracked = _tracked(db) if editable() else {}
    rows = []
    for a in recommended_actions(db):
        if a["iso_week"] > iso_week:
            continue
        ba = before_after(series.get(a["theme"], {}), a["iso_week"], complete)
        rows.append({**a, **ba, "verdict": _verdict(ba),
                     "status": tracked.get((a["iso_week"], a["theme"]), {}).get("status")})
    if not rows:
        st.info("No recommendations yet.", icon=":material/info:")
        return

    df = pd.DataFrame(rows).sort_values("iso_week", ascending=False)
    judged = df[~df["verdict"].isin(["Too early to tell", "No history for this theme"])]
    if len(judged):
        fell = (judged["verdict"].str.startswith("Fell")).sum()
        st.markdown(f"### Complaints fell after {fell} of {len(judged)} suggestions that are old enough to judge.")
    if not editable():
        st.caption("This public demo can't know whether Groww acted on a suggestion, so it follows all of them. "
                   "In a team's own copy, the PM marks which ones were done and this page follows those.")

    show = df.copy()
    show["week"] = [week_range_label(w) for w in show["iso_week"]]
    fmt = lambda v: f"{v:.0f}" if pd.notna(v) else "–"  # noqa: E731
    show["before_after"] = [f"{fmt(b)} → {fmt(a)}" for b, a in zip(show["before"], show["after"])]
    cols = ["week", "theme", "action", "before_after", "verdict"] + (["status"] if editable() else [])
    st.dataframe(
        show[cols], hide_index=True, width="stretch",
        column_config={
            "week": st.column_config.TextColumn("Suggested in", width="small"),
            "theme": st.column_config.TextColumn("Theme", width="small"),
            "action": st.column_config.TextColumn("Suggestion", width="medium"),
            "before_after": st.column_config.TextColumn("Complaints a week, before → after",
                                                        help="Average over up to 4 complete weeks each side"),
            "verdict": "What happened", "status": "Status",
        },
    )

    st.markdown("## Look closer")
    opts = list(range(len(show)))
    pick = st.selectbox("Suggestion", opts, format_func=lambda i: f"{show.iloc[i]['week']} · {show.iloc[i]['theme']}")
    r = show.iloc[pick]
    s = series.get(r["theme"], {})
    weeks = week_span(min(complete), max(complete)) if complete else []
    fig = go.Figure()
    fig.add_trace(go.Bar(x=[week_short(w) for w in weeks], y=[s.get(w, 0) if w in complete else None for w in weeks],
                         customdata=[week_range_label(w) for w in weeks],
                         marker=dict(color=[SERIES[0] if w != r["iso_week"] else MUTED for w in weeks],
                                     cornerradius=4),
                         hovertemplate="%{customdata}<br>%{y} complaints<extra></extra>", name=r["theme"]))
    style_fig(fig, height=260, y_title=f"{r['theme']} complaints per week")
    fig.update_layout(showlegend=False, bargap=0.35)
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    st.caption(f"Grey bar: the week the action was suggested ({r['week']}). Empty slots are weeks without "
               f"comparable data. Suggestion: {r['action']}")

    if editable():
        _status_editor(db, show)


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
