"""This week: what users talked about most, how they felt, and what to do. Readable in a minute."""
import html

import pandas as pd
import streamlit as st

from dashboard import nav
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import (
    coverage_by_week, previous_complete_week, pulse_note, theme_table, unthemed_count,
    week_range_label, week_summary,
)
from dashboard.ui import CRITICAL, GOOD, status_pill


def _fallback_headline(note) -> str:
    """Older notes have no headline sentence; build one from their numbers."""
    spikes = [p for p in note.pain_points if p.status == "spike"]
    if spikes:
        return f"**{spikes[0].theme}** complaints jumped this week."
    top = note.pain_points[0]
    return f"The biggest pain point is **{top.theme}**, with {top.complaints} complaints this week."


def _mood_bar(p) -> str:
    """Praise vs complaints for one theme: a thin two-part bar, labelled in words."""
    if p.reviews is None or p.complaints is None:
        return f'<p class="muted">{html.escape(p.detail)}</p>'
    praise = p.praise if p.praise is not None else p.reviews - p.complaints
    total = max(p.reviews, 1)
    pw, cw = 100 * praise / total, 100 * p.complaints / total
    vs = " · ".join(x for x in p.detail.split(" · ")[1:] if x not in ("biggest pain",))
    return (
        f'<div style="display:flex;height:8px;border-radius:4px;overflow:hidden;background:#EDEDEC;margin:6px 0 4px">'
        f'<div style="width:{pw:.1f}%;background:{GOOD}"></div>'
        f'<div style="width:2px;background:#fff"></div>'
        f'<div style="width:{cw:.1f}%;background:{CRITICAL}"></div></div>'
        f'<p class="muted" style="margin:0">{p.reviews} reviews: '
        f'<span style="color:{GOOD};font-weight:600">{praise} praise</span>, '
        f'<span style="color:{CRITICAL};font-weight:600">{p.complaints} complaints</span>'
        f'{" · " + html.escape(vs) if vs else ""}</p>'
    )


def _pills(p) -> str:
    out = status_pill("spike") if p.status == "spike" else ""
    if p.biggest_pain:
        out += '<span class="pill pill-spike">Biggest pain</span>'
    elif p.mostly_praise:
        out += '<span class="pill pill-below">Mostly praise</span>'
    return out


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
    new_format = bool(note and note.pain_points and note.pain_points[0].praise is not None)
    if note and note.pain_points:
        st.markdown(f"### {note.summary if new_format and note.summary else _fallback_headline(note)}")

    # Overall mood, compared with the last complete week
    now = week_summary(db, iso_week)
    prev_w = previous_complete_week(db, iso_week)
    prev = week_summary(db, prev_w) if prev_w else None
    vs = f"Compared with {week_range_label(prev_w)}." if prev_w else ""
    c1, c2, c3 = st.columns(3)
    c1.metric("Reviews analysed", f"{now.reviews:,}",
              delta=_delta(now.reviews, prev.reviews if prev else None, lambda d: f"{d:+,}"),
              delta_color="off",
              help="Reviews written this week that passed the filters (8+ words, no emoji-only or "
                   f"Hindi-script text). {vs}")
    c2.metric("Average rating", f"{now.avg_rating:.2f} ★" if now.avg_rating else "–",
              delta=_delta(now.avg_rating, prev.avg_rating if prev else None, lambda d: f"{d:+.2f}"),
              help=f"Mean star rating of this week's reviews. {vs}")
    c3.metric("Complaints", f"{now.complaint_share:.0%}" if now.complaint_share is not None else "–",
              delta=_delta(now.complaint_share, prev.complaint_share if prev else None, lambda d: f"{d * 100:+.0f} pts"),
              delta_color="inverse",
              help=f"Share of this week's reviews rated 1–3 stars; the rest (4–5 stars) is praise. Lower is better. {vs}")

    st.markdown("## Top 3 themes")
    st.markdown('<p class="muted">What users talked about most this week, how they felt about it, '
                'and one thing to do next.</p>', unsafe_allow_html=True)
    if not note or not note.pain_points:
        st.info("No pulse was generated for this week. The table below still shows what reviewers wrote about.",
                icon=":material/info:")
    else:
        for i, p in enumerate(note.pain_points, 1):
            key = f"callout-spike-{i}" if p.status == "spike" else f"callout-{i}"
            with st.container(key=key):
                st.markdown(f"**{i}. {p.theme}** {_pills(p)}", unsafe_allow_html=True)
                st.markdown(_mood_bar(p), unsafe_allow_html=True)
                if p.quote:
                    st.markdown(f'<div class="quote">“{html.escape(p.quote)}”</div>', unsafe_allow_html=True)
                if p.action:
                    st.markdown(f"**Next step:** {p.action}")
                kind = "Praise (4–5★)" if p.mostly_praise else "Complaints (1–3★)"
                label = "Read what users like →" if p.mostly_praise else "Read the complaints →"
                if st.button(label, key=f"read-{i}", type="tertiary"):
                    nav.go("reviews", reviews_theme=p.theme, reviews_kind=kind)
            st.write("")

    if note and (note.users_praise or note.users_ask):
        st.markdown("## What users are saying")
        st.markdown('<p class="muted">For support and messaging: what to keep saying, and what to explain better.</p>',
                    unsafe_allow_html=True)
        c1, c2 = st.columns(2)
        for col, title, text, kind, key in (
            (c1, "They like", note.users_praise, "Praise (4–5★)", "praise"),
            (c2, "They ask or are confused about", note.users_ask, "Questions and confusion", "ask"),
        ):
            if text:
                with col, st.container(key=f"callout-voice-{key}"):
                    st.markdown(f"**{title}**")
                    st.write(text)
                    if st.button("Read these reviews →", key=f"voice-{key}", type="tertiary"):
                        nav.go("reviews", reviews_kind=kind)

    st.markdown("## All themes this week")
    rows = theme_table(db, iso_week)
    if rows:
        df = pd.DataFrame(rows)
        df["share"] = (100 * df["complaints"] / df["reviews"]).round()
        st.dataframe(
            df[["theme", "reviews", "praise", "complaints", "share"]],
            hide_index=True, width="stretch",
            column_config={
                "theme": st.column_config.TextColumn("Theme"),
                "reviews": st.column_config.ProgressColumn(
                    "Reviews", format="%d", min_value=0, max_value=int(df["reviews"].max() or 1)),
                "praise": st.column_config.NumberColumn("Praise (4–5★)"),
                "complaints": st.column_config.NumberColumn("Complaints (1–3★)"),
                "share": st.column_config.NumberColumn("Share that are complaints", format="%d%%"),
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
            "- **Top 3 themes** are this week's themes with the most reviews. Two kinds always make the list: "
            "the theme with the most complaints (**Biggest pain**) and any **Spike**.\n"
            "- **Complaints** are reviews rated 1–3 stars; **praise** is 4–5 stars.\n"
            "- **Usual** is the theme's average complaints per week over the previous 12 weeks, counting only "
            "weeks where the Play Store was fully collected. **Spike** means at least 1.5× that, and at least 10.\n"
            "- General reviews such as \"great app\" or \"worst app\" count toward the mood numbers but aren't "
            "a theme, because they don't name a part of the product.\n"
            "- Quotes are copied word for word from reviews, with names and account numbers removed.\n"
            "- **Next steps** and the **What users are saying** lines are written by an LLM from this week's "
            "reviews; treat them as a starting point."
        )
