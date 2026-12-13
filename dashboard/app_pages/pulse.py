import datetime
import json
import uuid

import pandas as pd
import streamlit as st

from dashboard.config import UNTHEMED_LABELS
from dashboard.db import ReadOnlyDB, GuardedWriter
from dashboard.metrics import Metrics
from dashboard.ui import render_guarded, status_color


def _canonical_run_id(db: ReadOnlyDB, iso_week: str):
    row = db.one("SELECT run_id FROM v_canonical_run WHERE iso_week = ?", [iso_week])
    return row["run_id"] if row else None


def render(db: ReadOnlyDB, iso_week: str):
    st.header(f"Pulse: {iso_week}")
    metrics = Metrics(db)

    # 1. Status ribbon
    m23 = metrics.m23_source_coverage(iso_week)
    coverage = render_guarded(m23, lambda v: f"Missing {v} weeks of source data" if v >= 2 else "All sources healthy")
    st.info(f"Pipeline status: {coverage}")

    # 2. KPI strip
    m01 = metrics.m01_volume(iso_week)
    m04 = metrics.m04_health(iso_week)
    m06 = metrics.m06_avg_rating(iso_week)

    total_row = db.one(
        "SELECT COUNT(*) AS n FROM reviews WHERE source IN ('app_store_in', 'play_store_in')"
    )

    # Week-over-week deltas against the previous week with data.
    prev_row = db.one(
        "SELECT iso_week FROM v_weekly_volume WHERE iso_week < ? ORDER BY iso_week DESC LIMIT 1",
        [iso_week],
    )
    prev_week = prev_row["iso_week"] if prev_row else None
    prev_m01 = metrics.m01_volume(prev_week) if prev_week else None
    prev_m06 = metrics.m06_avg_rating(prev_week) if prev_week else None
    prev_m04 = metrics.m04_health(prev_week) if prev_week else None

    col1, col2, col3 = st.columns(3)
    col1.metric(
        "Admitted volume (this week)",
        m01 if m01 is not None else "N/A",
        delta=(m01 - prev_m01) if (m01 is not None and prev_m01) else None,
        help=f"Reviews admitted in {iso_week}. All weeks combined: {total_row['n']:,}. "
        "Delta compares to the previous week.",
        border=True,
    )
    rating_delta = None
    if m06 and m06.value is not None and prev_m06 and prev_m06.value is not None:
        rating_delta = f"{m06.value - prev_m06.value:+.2f}"
    col2.metric(
        "Avg rating",
        render_guarded(m06, lambda v: f"★{v:.2f}"),
        delta=rating_delta,
        help="Average star rating of this week's admitted reviews "
        "(each week stands alone — not a rolling average).",
        border=True,
    )
    health_delta = None
    if m04 and m04.value is not None and prev_m04 and prev_m04.value is not None:
        health_delta = f"{m04.value - prev_m04.value:+.1f}"
    col3.metric(
        "Health (M-04)",
        render_guarded(m04, lambda v: f"{v:+.1f}"),
        delta=health_delta,
        help="Sentiment balance: % positive reviews (4–5★) minus % negative "
        "(1–2★). Above 0 = more praise than complaints; the bigger the "
        "number, the healthier the week.",
        border=True,
    )

    st.markdown("---")

    # 3. Recommendations feed
    st.subheader("Recommendations")
    recs = db.query(
        "SELECT rec_id, rule_id, canonical_theme_id, payload_json, status FROM recommendations WHERE iso_week = ? AND status = 'new'",
        [iso_week],
    )
    if recs:
        for r in recs:
            payload = json.loads(r["payload_json"])
            color = status_color(payload.get("level", "info"))
            with st.container(border=True):
                st.markdown(f"**:{color}[{payload.get('title')}]**")
                st.write(payload.get("desc"))

                col_dismiss, col_action = st.columns([1, 10])
                if col_dismiss.button("Dismiss", key=f"dismiss_{r['rec_id']}"):
                    with GuardedWriter(db.db_path, scope="ui") as writer:
                        writer.execute(
                            "UPDATE recommendations SET status = 'dismissed' WHERE rec_id = ?",
                            [r["rec_id"]],
                        )
                    st.rerun()
                # "All clear" / informational cards aren't actionable work items.
                actionable = payload.get("level") in ("crit", "warn")
                if actionable and col_action.button("Create action", key=f"action_{r['rec_id']}"):
                    run_id = _canonical_run_id(db, iso_week)
                    now = datetime.datetime.utcnow().isoformat()
                    with GuardedWriter(db.db_path, scope="ui") as writer:
                        writer.execute(
                            "UPDATE recommendations SET status = 'actioned' WHERE rec_id = ?",
                            [r["rec_id"]],
                        )
                        writer.execute(
                            "INSERT INTO actions (action_id, iso_week, run_id, canonical_theme_id, text, status, created_at, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, 'accepted', ?, ?)",
                            [str(uuid.uuid4()), iso_week, run_id, r["canonical_theme_id"], payload.get("title", ""), now, now],
                        )
                    st.rerun()
    else:
        st.success("No new recommendations this week.")

    # Handled cards stay visible for context; only triage happens above.
    handled = db.query(
        "SELECT rule_id, payload_json, status FROM recommendations "
        "WHERE iso_week = ? AND status != 'new' ORDER BY created_at",
        [iso_week],
    )
    if handled:
        with st.expander(f"Handled recommendations ({len(handled)})"):
            for r in handled:
                payload = json.loads(r["payload_json"])
                st.markdown(
                    f"**{payload.get('title')}** — {payload.get('desc')}  \n"
                    f":gray[{r['rule_id']} · {r['status']}]"
                )

    # 4. Theme priority board (unthemed residue is coverage, not a theme)
    st.subheader("Theme priority board")
    themes = db.query(
        "SELECT DISTINCT theme_id, label FROM v_theme_week WHERE iso_week = ?", [iso_week]
    )
    unthemed_count = 0
    theme_data = []
    for t in themes:
        tid = t["theme_id"]
        if t["label"] in UNTHEMED_LABELS:
            row = db.one(
                "SELECT COUNT(DISTINCT review_id) AS n FROM v_theme_week WHERE theme_id = ? AND iso_week = ?",
                [tid, iso_week],
            )
            unthemed_count += row["n"] if row else 0
            continue
        m11 = metrics.m11_theme_priority(tid, iso_week)
        priority = m11.value if m11 and m11.value else 0
        theme_data.append(
            {
                "Theme": t["label"],
                "Priority": round(priority, 1),
                "Share": render_guarded(metrics.m08_theme_share(tid, iso_week), lambda v: f"{v:.1f}%"),
                "Severity": render_guarded(metrics.m09_theme_severity(tid, iso_week), lambda v: f"{v:.2f}"),
            }
        )
    theme_data.sort(key=lambda x: x["Priority"], reverse=True)
    if theme_data:
        st.dataframe(theme_data, width="stretch", hide_index=True)
        if m01:
            themed_pct = (m01 - unthemed_count) / m01 * 100.0
            st.caption(
                f"Theme coverage: {themed_pct:.0f}% — {unthemed_count} of {m01} reviews "
                "matched no theme (browse them on the Themes page)."
            )
    else:
        st.write("No themes found for this week.")

    # 5. Top-3 detail cards
    if theme_data:
        st.subheader("Top themes")
        cols = st.columns(min(3, len(theme_data)))
        for col, t in zip(cols, theme_data[:3]):
            with col, st.container(border=True):
                st.markdown(f"**{t['Theme']}**")
                st.write(f"Share: {t['Share']}")
                st.write(f"Severity: {t['Severity']}")

    # 6. Health trend
    st.subheader("Health trend")
    week_rows = db.query(
        "SELECT iso_week, admitted_volume FROM v_weekly_volume WHERE iso_week <= ? ORDER BY iso_week DESC LIMIT 12",
        [iso_week],
    )
    if week_rows:
        history = []
        for row in reversed(week_rows):
            w = row["iso_week"]
            h = metrics.m04_health(w)
            history.append(
                {
                    "Week": w,
                    "Volume": row["admitted_volume"],
                    "Health": h.value if h else None,
                }
            )
        df = pd.DataFrame(history).set_index("Week")
        chart_col1, chart_col2 = st.columns(2)
        with chart_col1:
            st.caption("Admitted volume")
            st.bar_chart(df["Volume"], height=220)
        with chart_col2:
            st.caption("Health score (M-04, %positive − %negative)")
            st.line_chart(df["Health"], height=220)
    else:
        st.write("No volume history yet.")

    # 7. Artifact footer
    st.markdown("---")
    st.caption("Artifacts: Pipeline Run Data | Filter Audit | Scrub Report")
