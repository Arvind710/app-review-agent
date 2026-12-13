import pandas as pd
import streamlit as st

from dashboard.db import ReadOnlyDB, GuardedWriter, WritePathViolation
from dashboard.metrics import Metrics
from dashboard.contracts import DataContracts
from dashboard.guards import GuardState
from dashboard.ui import measure_time


def render(db: ReadOnlyDB, iso_week: str):
    st.header(f"Pipeline health & operations: {iso_week}")
    metrics = Metrics(db)
    contracts = DataContracts(db)

    with measure_time("Ops Page Render"):
        st.subheader("1. Data quality contracts")
        st.caption(
            "Automated consistency checks on this week's data. All green means "
            "the numbers on the other pages can be trusted; any red means a "
            "pipeline issue is skewing them."
        )
        dq_results = contracts.run_all_checks(iso_week)
        dq_cols = st.columns(4)
        for i, (name, passed) in enumerate(dq_results.items()):
            icon = (
                ":green[:material/check_circle:]" if passed else ":red[:material/cancel:]"
            )
            dq_cols[i % 4].markdown(f"{icon} **{name}**")

        st.subheader("2. Funnel (M-02) & filter audit (M-20)")
        st.caption(
            "How many raw reviews made it into the analysis vs were filtered "
            "out, and why. A spike in filtered reviews explains a drop in volume "
            "elsewhere."
        )
        col1, col2 = st.columns(2)
        with col1:
            st.write("**Admission funnel**")
            m01 = metrics.m01_volume(iso_week)
            m02 = metrics.m02_volume_filtered(iso_week)
            if m02.state == GuardState.OK:
                st.metric("Total admitted (M-01)", m01)
                st.metric(
                    "Total filtered (M-02)"
                    + (" — all weeks" if m02.why == "all-time" else ""),
                    m02.value,
                )
            else:
                st.warning("Funnel data unavailable.")

        with col2:
            st.write("**Filter reasons (M-20)**")
            m20 = metrics.m20_filter_audit(iso_week)
            if m20.state == GuardState.OK and m20.value:
                st.dataframe(m20.value, width="stretch", hide_index=True)
                if m20.why == "all-time":
                    st.caption(
                        ":material/info: All-weeks totals — these audits were "
                        "recorded by an ingest run that didn't tag a run id, "
                        "so they can't be attributed to individual weeks."
                    )
                st.caption(
                    "too_short = under 8 words, too little signal to theme · "
                    "has_emoji = contains emoji, treated as noise · "
                    "hindi_language = majority Devanagari script, which the "
                    "theming pipeline can't process yet."
                )
            else:
                st.info("No filter audit data recorded yet.")

        st.subheader("3. LLM usage (M-22)")
        m22 = metrics.m22_groq_gauges(iso_week)
        if m22.state == GuardState.OK:
            cols = st.columns(3)
            cols[0].metric("Total tokens", f"{m22.value['tokens']:,}")
            cols[1].metric("Total requests", f"{m22.value['requests']:,}")
            cols[2].markdown("**Limits:** 1,000 TPM / 100,000 TPD / ≤3 calls per text")
        else:
            st.info("No LLM usage recorded.")

        st.subheader("4. Run history & stages")
        st.caption(
            "Every pipeline execution, newest first. The 'Canonical' run per "
            "week is the one every dashboard number is computed from; "
            "low_signal = 1 marks weeks with too few reviews for alerts."
        )
        runs = db.query(
            """
            SELECT r.run_id, r.iso_week, r.stage, r.status, r.timestamp, r.low_signal,
                   CASE WHEN cr.run_id IS NOT NULL THEN 'Canonical' ELSE '' END as canonical
            FROM runs r
            LEFT JOIN v_canonical_run cr ON r.run_id = cr.run_id
            ORDER BY r.timestamp DESC LIMIT 20
            """
        )
        if runs:
            df_runs = pd.DataFrame([dict(r) for r in runs])
            df_runs["run_id"] = df_runs["run_id"].str[:12] + "…"
            st.dataframe(df_runs, width="stretch", hide_index=True)
        else:
            st.info("No runs found.")

        st.subheader("5. MCP export history (M-24)")
        st.caption("Weekly digests and quote exports sent to Gmail / Google Docs.")
        m24 = metrics.m24_mcp_history()
        if m24.state == GuardState.OK and m24.value:
            st.dataframe(pd.DataFrame(m24.value), width="stretch", hide_index=True)
        else:
            st.info("No exports recorded yet.")

        st.subheader("6. Ambiguous lineage queue")
        st.caption(
            "Themes the matcher couldn't confidently link to their history "
            "across weeks; use the re-link tool to resolve them manually."
        )
        ambiguous_rows = db.query(
            "SELECT theme_id, label, canonical_theme_id, match_score, first_seen_week FROM theme_lineage WHERE ambiguous = 1"
        )
        if not ambiguous_rows:
            st.info("No ambiguous lineages detected.")
            return

        st.dataframe(pd.DataFrame([dict(r) for r in ambiguous_rows]), width="stretch", hide_index=True)

        with st.expander("Manual re-link tool"):
            with st.form("relink_form"):
                source_theme = st.selectbox(
                    "Source theme (ambiguous)",
                    [r["theme_id"] for r in ambiguous_rows],
                    format_func=lambda tid: next(
                        r["label"] for r in ambiguous_rows if r["theme_id"] == tid
                    ),
                )
                canonical_rows = db.query(
                    "SELECT DISTINCT canonical_theme_id, label FROM theme_lineage ORDER BY label"
                )
                target_canonical = st.selectbox(
                    "Target canonical theme",
                    [r["canonical_theme_id"] for r in canonical_rows],
                    format_func=lambda tid: next(
                        r["label"] for r in canonical_rows if r["canonical_theme_id"] == tid
                    ),
                )
                if st.form_submit_button("Re-link"):
                    if source_theme and target_canonical:
                        try:
                            with GuardedWriter(db.db_path, scope="ui") as writer:
                                writer.execute(
                                    "UPDATE theme_lineage SET canonical_theme_id = ?, match_method = 'manual', ambiguous = 0 WHERE theme_id = ?",
                                    [target_canonical, source_theme],
                                )
                            st.success("Re-linked successfully. Postrun will rebuild trends.")
                            st.rerun()
                        except WritePathViolation as e:
                            st.error(f"Write failed: {e}")
