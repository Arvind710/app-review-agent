import datetime

import pandas as pd
import streamlit as st
import uuid

from dashboard.config import UNTHEMED_LABELS
from dashboard.db import ReadOnlyDB, GuardedWriter
from dashboard.metrics import Metrics


def render(db: ReadOnlyDB, iso_week: str):
    st.header(f"Actions tracker: {iso_week}")
    metrics = Metrics(db)

    # 1. Manual add-action form
    with st.expander("Add manual action"):
        themes = db.query(
            "SELECT DISTINCT theme_id, label FROM v_theme_week WHERE iso_week = ?", [iso_week]
        )
        theme_opts = {t["theme_id"]: t["label"] for t in themes if t["label"] not in UNTHEMED_LABELS}
        if not theme_opts:
            st.info("No themes this week to attach an action to.")
        else:
            with st.form("add_action_form"):
                action_text = st.text_input("Action description")
                selected_theme = st.selectbox(
                    "Theme", options=list(theme_opts.keys()), format_func=lambda x: theme_opts[x]
                )
                if st.form_submit_button("Create action"):
                    if not action_text:
                        st.warning("Please enter an action description.")
                    else:
                        run_row = db.one(
                            "SELECT run_id FROM v_canonical_run WHERE iso_week = ?", [iso_week]
                        )
                        run_id = run_row["run_id"] if run_row else None
                        now = datetime.datetime.utcnow().isoformat()
                        with GuardedWriter(db.db_path, scope="ui") as writer:
                            writer.execute(
                                "INSERT INTO actions (action_id, iso_week, run_id, canonical_theme_id, text, status, created_at, updated_at) "
                                "VALUES (?, ?, ?, ?, ?, 'proposed', ?, ?)",
                                [str(uuid.uuid4()), iso_week, run_id, selected_theme, action_text, now, now],
                            )
                        st.success("Action created!")
                        st.rerun()

    # 2. Actions table
    st.subheader("Tracked actions")
    actions = db.query(
        "SELECT action_id, iso_week, canonical_theme_id, text, status, created_at FROM actions ORDER BY created_at DESC"
    )
    if not actions:
        st.write("No actions tracked yet.")
        return

    table_data = []
    for a in actions:
        # Actions may carry a weekly or canonical theme id; lineage knows both.
        theme_row = db.one(
            "SELECT label FROM theme_lineage WHERE theme_id = ? OR canonical_theme_id = ? LIMIT 1",
            [a["canonical_theme_id"], a["canonical_theme_id"]],
        )
        label = theme_row["label"] if theme_row else a["canonical_theme_id"]
        try:
            age_days = (datetime.datetime.utcnow() - datetime.datetime.fromisoformat(a["created_at"])).days
        except (ValueError, TypeError):
            age_days = None
        table_data.append(
            {
                "Action": a["text"],
                "Week": a["iso_week"],
                "Theme": label,
                "Status": a["status"],
                "Age (days)": age_days,
            }
        )
    st.dataframe(table_data, width="stretch", hide_index=True)

    # 3. Status editor (lifecycle: proposed → accepted → in_progress → done/dropped)
    with st.expander("Update action status"):
        action_labels = {
            a["action_id"]: f"{a['text']} ({a['iso_week']} · {a['status']})" for a in actions
        }
        with st.form("update_status_form"):
            target = st.selectbox(
                "Action", list(action_labels.keys()), format_func=lambda x: action_labels[x]
            )
            new_status = st.selectbox(
                "New status", ["proposed", "accepted", "in_progress", "done", "dropped"]
            )
            if st.form_submit_button("Update status"):
                now = datetime.datetime.utcnow().isoformat()
                with GuardedWriter(db.db_path, scope="ui") as writer:
                    writer.execute(
                        "UPDATE actions SET status = ?, updated_at = ? WHERE action_id = ?",
                        [new_status, now, target],
                    )
                st.success("Status updated.")
                st.rerun()

    # 4. Payoff chart
    st.markdown("---")
    st.subheader("Payoff view")
    labels = {a["action_id"]: f"{a['text']} ({a['iso_week']})" for a in actions}
    selected_action = st.selectbox(
        "Select action to view payoff", list(labels.keys()), format_func=lambda x: labels[x]
    )
    if selected_action:
        action_record = next(a for a in actions if a["action_id"] == selected_action)
        st.write(f"**Action week:** {action_record['iso_week']} | **Status:** {action_record['status']}")

        trend_data = metrics.get_theme_trend_history(action_record["canonical_theme_id"], iso_week)
        if trend_data and any(t["share"] for t in trend_data):
            df_trend = pd.DataFrame(trend_data)
            st.line_chart(df_trend.set_index("week")["share"], height=240)
            st.caption(f"Theme share trend; action created in {action_record['iso_week']}.")
        else:
            st.info("No share history available for this action's theme.")
