"""This week: what's hurting users most, is it unusual, and what to do. Readable in a minute."""
import pandas as pd
import streamlit as st

from dashboard import nav
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import (
    coverage_by_week, previous_complete_week, pulse_note, theme_table, unthemed_count,
    week_range_label, week_summary,
)
from dashboard.ui import status_pill


def _headline(note) -> str:
    spikes = [p for p in note.pain_points if p.status == "spike"]
    if spikes:
        p = spikes[0]
        return f"**{p.theme}** complaints jumped this week: {p.detail.split(' · ')[-1].replace('up ', '')}."
    top = note.pain_points[0]
    tail = " No theme is unusually high this week." if any(p.status == "normal" for p in note.pain_points) else ""
    return f"The biggest pain point is **{top.theme}**, with {top.complaints} complaints this week.{tail}"


def _delta(now, before, fmt):
    return fmt(now - before) if (now is not None and before is not None) else None


def render(db: ReadOnlyDB, iso_week: str):
    st.title("This week")
    st.markdown(f'<p class="muted">{week_range_label(iso_week)} · Groww · App Store and Play Store reviews</p>',
                unsafe_allow_html=True)

    cov = coverage_by_week(db).get(iso_week)
    if cov and cov.note:
        st.warning(cov.note, icon=":material/info:")

    note = pulse_note(db, iso_week)
    if note and note.pain_points:
        st.markdown(f"### {_headline(note)}")

    # Three numbers, each compared with the last complete week
    now = week_summary(db, iso_week)
    prev_w = previous_complete_week(db, iso_week)
    prev = week_summary(db, prev_w) if prev_w else None
    c1, c2, c3 = st.columns(3)
    c1.metric("Reviews analysed", f"{now.reviews:,}",
              delta=_delta(now.reviews, prev.reviews if prev else None, lambda d: f"{d:+,}"),
              delta_color="off",
              help="Reviews written this week that passed the filters (8+ words, no emoji-only or Hindi-script text). "
                   f"Compared with {week_range_label(prev_w) if prev_w else 'the previous week'}.")
    c2.metric("Average rating", f"{now.avg_rating:.2f} ★" if now.avg_rating else "–",
              delta=_delta(now.avg_rating, prev.avg_rating if prev else None, lambda d: f"{d:+.2f}"),
              help="Mean star rating of this week's reviews.")
    c3.metric("Complaints", f"{now.complaint_share:.0%}" if now.complaint_share is not None else "–",
              delta=_delta(now.complaint_share, prev.complaint_share if prev else None, lambda d: f"{d * 100:+.0f} pts"),
              delta_color="inverse",
              help="Share of this week's reviews rated 1–3 stars. Lower is better.")

    st.markdown("## Top 3 pain points")
    if not note or not note.pain_points:
        st.info("No pulse was generated for this week, so there are no ranked pain points. "
                "The theme table below still shows what reviewers wrote about.", icon=":material/info:")
    else:
        for i, p in enumerate(note.pain_points, 1):
            key = f"callout-spike-{i}" if p.status == "spike" else f"callout-{i}"
            with st.container(key=key):
                st.markdown(f"**{i}. {p.theme}** {status_pill(p.status)}", unsafe_allow_html=True)
                st.markdown(f'<p class="muted">{p.detail}</p>', unsafe_allow_html=True)
                if p.quote:
                    st.markdown(f'<div class="quote">“{p.quote}”</div>', unsafe_allow_html=True)
                if p.action:
                    st.markdown(f"**Suggested action:** {p.action}")
                if st.button("Read these reviews →", key=f"read-{i}", type="tertiary"):
                    nav.go("reviews", reviews_theme=p.theme, reviews_scope="week", reviews_rating="Complaints (1–3★)")
            st.write("")
        with st.expander("Read the full weekly summary"):
            st.write(note.summary or "No summary.")
            if note.generated:
                st.caption(note.generated)

    st.markdown("## All themes this week")
    rows = theme_table(db, iso_week)
    if rows:
        df = pd.DataFrame(rows)
        df["share"] = df["complaints"] / df["reviews"]
        st.dataframe(
            df[["theme", "complaints", "reviews", "share"]],
            hide_index=True, width="stretch",
            column_config={
                "theme": st.column_config.TextColumn("Theme"),
                "complaints": st.column_config.ProgressColumn(
                    "Complaints (1–3★)", format="%d", min_value=0, max_value=int(df["complaints"].max() or 1)),
                "reviews": st.column_config.NumberColumn("Reviews"),
                "share": st.column_config.NumberColumn("Share that are complaints", format="percent"),
            },
        )
        other = unthemed_count(db, iso_week)
        if other:
            st.caption(f"{other} more reviews matched no theme (very short, vague or mixed-language). "
                       "They're readable on the Reviews page.")
    else:
        st.caption("No themed reviews for this week.")

    with st.expander("How to read this page"):
        st.markdown(
            "- **Complaints** are reviews rated 1–3 stars.\n"
            "- **Top 3 pain points** are this week's themes with the most complaints. A theme whose complaints "
            "are unusually high always makes the list.\n"
            "- **Usual level** is the theme's average complaints per week over the previous 12 weeks, "
            "counting only weeks where both stores were collected. **Spike** means at least 1.5× that, "
            "and at least 10 complaints.\n"
            "- Quotes are copied word for word from reviews, with names and account numbers removed.\n"
            "- The **suggested actions** are written by an LLM from this week's complaints; treat them as a starting point."
        )
