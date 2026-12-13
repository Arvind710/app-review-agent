"""Trends: is it getting better or worse, which themes are moving, and did a release cause it?"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import html

from dashboard import nav
from dashboard.db import ReadOnlyDB
from dashboard.insights import findings, themes_worth_charting
from dashboard.pulse_data import (
    compare_with_previous, complaint_level, coverage_by_week, insight_frames, pulse_note, theme_complaints_by_week,
    theme_palette, top_themes_by_week, usual_complaint_share, version_reports, version_theme_mix, version_weekly,
    version_weeks, versions_in_use, week_options, week_range_label, week_short, weekly_overview,
)
from dashboard.ui import MUTED, PLOTLY_CONFIG, SERIES, style_fig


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
    tab_lines, tab_top = st.tabs(["Compare themes", "Top 3 each week"])
    with tab_lines:
        _theme_lines(db, df, complete, iso_week)
    with tab_top:
        _top3_table(db, sorted((w for w in complete), reverse=True))

    # 4. Tested patterns across every comparable week
    _patterns(db, iso_week)

    # 5. Releases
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
    measure = c2.segmented_control("Show", ["Complaints", "Reviews"], default="Complaints", key="tr_measure",
                                   help="As a share of each week's reviews: weekly volume varies (from about 450 "
                                        "to under 200), so raw counts would mostly show how busy a week was.") \
        or "Complaints"
    col = "complaints" if measure == "Complaints" else "reviews"
    shown_weeks = [w for w in df["iso_week"] if w in complete]
    # Options in a fixed order (biggest overall first), so switching Reviews and
    # Complaints never changes the widget and the picked themes stay picked
    all_themes = list(tw.groupby("theme")["reviews"].sum().sort_values(ascending=False).index)
    picks = _default_picks(tw, df, shown_weeks)
    if "tr_themes" not in st.session_state or not set(st.session_state["tr_themes"]) <= set(all_themes):
        st.session_state["tr_themes"] = [p.theme for p in picks] or all_themes[:3]
    picked = c1.multiselect("Themes", all_themes, key="tr_themes",
                            help="Starts with the themes whose complaints moved most visibly.")
    colors = theme_palette(db)
    shown = df["iso_week"].tolist()  # the same weeks as the charts above
    total = df.set_index("iso_week")["reviews"]
    fig = go.Figure()
    for t in picked:
        series = tw[tw["theme"] == t].set_index("iso_week")[col]
        y = [series.get(w, 0) / total[w] if w in complete and total.get(w) else None for w in shown]
        what = "of all reviews were complaints about it" if col == "complaints" else "of all reviews were about it"
        _line(fig, shown, y, t, colors[t], f"{t}: %{{y:.1%}} {what}<extra></extra>")
    style_fig(fig, height=320, percent=True,
              y_title="Complaints, % of the week's reviews" if col == "complaints" else "% of the week's reviews")
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)
    why = [f"{p.theme} {p.why}" for p in picks if p.why != "is the biggest"]
    lead = (f"Picked to show what moved in complaints since {week_short(shown_weeks[0])}: "
            f"{'; '.join(why)}. " if why and shown_weeks else "")
    st.caption(f"{lead}Each theme keeps the same colour on every chart. Hover a week to compare themes.")


def _default_picks(tw: pd.DataFrame, df: pd.DataFrame, weeks: list):
    """Themes whose complaint share diverged or spiked over the charted weeks."""
    if not weeks:
        return []
    # On complaints per 100 reviews, the numbers the chart opens on, so the
    # divergence or spike the pick is for is what the reader sees
    total = df.set_index("iso_week")["reviews"]
    t = tw[tw["iso_week"].isin(weeks)].pivot_table(index="iso_week", columns="theme", values="complaints",
                                                   aggfunc="sum", fill_value=0).reindex(weeks, fill_value=0)
    return themes_worth_charting(t.div(total.reindex(weeks), axis=0) * 100)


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
    st.markdown("## App versions")
    if worse_now:
        r = worse_now[0]
        about = f", mostly about {r.stands_out}" if r.stands_out else ""
        st.markdown(f"### Version {r.version} gets more complaints than other versions in use: "
                    f"{r.complaint_share:.0%} of its reviews, against {r.others_complaint_share:.0%}{about}")
    elif in_use:
        newest = in_use[0]
        better = [r.version for r in in_use if r.verdict == "Better"]
        vs = (f" ({newest.complaint_share:.0%} of its reviews, against {newest.others_complaint_share:.0%})"
              if newest.others_complaint_share is not None else "")
        tail = f". {', '.join(better)} got fewer" if better else ""
        st.markdown(f"### The newest version, {newest.version}, gets about as many complaints as the others"
                    f"{vs}{tail}")
    else:
        st.markdown("### No app version gets noticeably more complaints than the others")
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
        "First seen": week_short(r.first_week),
        "Reviews": r.reviews,
        "Reached": f"{r.peak_share:.0%} of reviews" if r.peak_share is not None else "–",
        "Now": f"{r.latest_share:.0%}" if r.latest_share else "–",
        "Complaints": f"{r.complaint_share:.0%} vs {r.others_complaint_share:.0%}" if r.others_complaint_share is not None else f"{r.complaint_share:.0%}",
        "Rating": (f"{r.avg_rating:.1f}★ vs {r.others_avg_rating:.1f}★"
                   if r.avg_rating is not None and r.others_avg_rating is not None else "–"),
        "Stands out": f"{r.stands_out} ({r.stands_out_ratio:.1f}×)" if r.stands_out else "–",
        "Verdict": {"Worse": "🔺 Worse", "Better": "▾ Better", "Same": "• Same"}.get(r.verdict, r.verdict),
    } for r in reports]
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("Counted only in weeks where the Play Store was fully collected. "
               "“vs” is the other versions in the same weeks. Worse or Better means the gap in complaint share is "
               "bigger than chance would explain (about 2 standard errors). “Stands out” is a theme whose share "
               "of this version's complaints is at least 1.5× its share elsewhere. “Reached” is the largest share of a "
               "week's reviews that came from this version, a sign of how far its rollout got (a new version with "
               "a small share is usually still rolling out). “Now” is its share of reviews in the latest week.")

    st.markdown("### Look at one version")
    c1, c2 = st.columns([2, 1])
    names = [r.version for r in reports]
    ver = c1.selectbox("Version", names, key="tr_version",
                       index=names.index(worse[0].version) if worse_now else 0)
    with c2:
        st.write("")
        st.write("")
        if st.button("Read this version's reviews →", type="tertiary", key="tr_ver_reviews"):
            nav.go("reviews", reviews_version=ver, reviews_scope="all", reviews_kind="Complaints (1–3★)")
    _one_version(db, ver, reports, complete, iso_week)


def _verdict_words(verdict: str, better: str = "fewer", worse: str = "more") -> str:
    return {"Worse": f"**{worse} complaints**", "Better": f"**{better} complaints**",
            "Same": "about the same complaints", "Too few reviews": "too few reviews to tell"}[verdict]


def _one_version(db: ReadOnlyDB, ver: str, reports, complete: set, iso_week: str):
    """One version: how far it rolled out, against the release before it and the
    other versions in its weeks, what its complaints are about, and week by week."""
    r = next(x for x in reports if x.version == ver)
    reach = f" · reached {r.peak_share:.0%} of a week's reviews" if r.peak_share is not None else ""
    st.markdown(f'<p class="muted" style="margin-top:-6px">First seen {week_range_label(r.first_week)} · '
                f'{r.reviews} reviews over {r.weeks} week{"s" if r.weeks != 1 else ""}{reach}</p>',
                unsafe_allow_html=True)
    lines = []
    prev = compare_with_previous(db, ver, reports, complete)
    if prev and prev.weeks:
        rating = (f", rating {prev.avg_rating:.1f}★ against {prev.other_avg_rating:.1f}★"
                  if prev.avg_rating is not None and prev.other_avg_rating is not None else "")
        lines.append(f"- **Against the version before it ({prev.other})**, in the {prev.weeks} week"
                     f"{'s' if prev.weeks != 1 else ''} both were in use: {_verdict_words(prev.verdict)} "
                     f"({prev.complaint_share:.0%} of {prev.n} reviews, against {prev.other_complaint_share:.0%} "
                     f"of {prev.other_n}){rating}.")
    elif prev:
        lines.append(f"- **Against the version before it ({prev.other})**: never in use in the same weeks, "
                     "so not compared.")
    if r.others_complaint_share is not None:
        lines.append(f"- **Against all other versions in its weeks**: {_verdict_words(r.verdict)} "
                     f"({r.complaint_share:.0%} against {r.others_complaint_share:.0%}).")
    if lines:
        st.markdown("\n".join(lines))

    mix = version_theme_mix(db, ver, version_weeks(db, ver, complete))
    if mix:
        rows = ""
        for m in mix:
            others = f"{m['others']:.0%}" if m["others"] is not None else "–"
            flag = (' <span class="pill pill-spike">Stands out</span>'
                    if m["others"] and m["mine"] >= 1.5 * m["others"] and m["count"] >= 5 else "")
            rows += (f"<tr><td>{html.escape(m['theme'])}{flag}</td><td>{m['mine']:.0%}</td>"
                     f"<td>{others}</td></tr>")
        st.markdown("**What its complaints are about**")
        st.markdown('<table class="plain-table"><thead><tr><th>Theme</th><th>This version</th>'
                    f'<th>Other versions, same weeks</th></tr></thead><tbody>{rows}</tbody></table>',
                    unsafe_allow_html=True)
        st.caption("Share of each side's complaints. “Stands out” means at least 1.5× the share elsewhere, "
                   "from 5 or more complaints.")

    weekly = version_weekly(db, ver, iso_week)
    if 0 < len(weekly) < 3:
        st.caption(f"{ver} has {len(weekly)} week{'s' if len(weekly) > 1 else ''} of reviews so far; the week-by-week "
                   "chart appears from 3.")
    elif weekly:
        st.markdown("**Week by week**")
        fig = go.Figure()
        wk = [x["iso_week"] for x in weekly]
        _line(fig, wk, [x["share"] for x in weekly], f"{ver}", SERIES[1],
              f"%{{customdata}}<br>{ver}: %{{y:.0%}} complaints<extra></extra>")
        _line(fig, wk, [x["others_share"] for x in weekly], "Other versions", "#A5A39E",
              "%{customdata}<br>Other versions: %{y:.0%} complaints<extra></extra>")
        style_fig(fig, height=240, percent=True, y_title="Share of reviews that are complaints")
        st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)


def _patterns(db: ReadOnlyDB, iso_week: str):
    """Patterns tested across every comparable week; each shown only if beyond chance."""
    cov = coverage_by_week(db)
    weeks = sorted(w for w in week_options(db) if w <= iso_week and cov.get(w) and cov[w].complete)
    if len(weeks) < 12:
        return
    reviews, themes = insight_frames(db, weeks)
    f = findings(reviews, themes, weeks)
    since = week_short(weeks[0])
    st.markdown("## What the numbers say")
    st.markdown(f'<p class="muted">Patterns tested across all {len(weeks)} comparable weeks since {since}. '
                'Each is shown only if it is beyond chance.</p>', unsafe_allow_html=True)

    m = f.market
    if m and m.significant:
        with st.container(key="callout-pattern-market"):
            gap = "higher" if m.share_open > m.share_closed else "lower"
            st.markdown(f"**Complaints are {gap} while the stock market is open.** {m.share_open:.0%} of reviews "
                        f"posted on weekdays between 9:15 and 15:30 IST are complaints, against "
                        f"{m.share_closed:.0%} at other times.")
            about = f" · the extra complaints lean to {' and '.join(m.themes_up)}" if m.themes_up else ""
            st.markdown(f'<p class="muted">{gap.capitalize()} in {m.weeks_higher} of {m.weeks} weeks · average '
                        f'rating {m.rating_open:.1f}★ against {m.rating_closed:.1f}★ · {m.n_open:,} and '
                        f'{m.n_closed:,} reviews{about}.</p>', unsafe_allow_html=True)
            st.markdown("**So what:** the app is judged hardest when people are trading. Release freezes, "
                        "capacity and support staffing matter most in those hours.")
            h = m.by_hour[m.by_hour["reviews"] >= 30]
            fig = go.Figure(go.Bar(
                x=h["hour"], y=h["share"], marker_color=[SERIES[0] if 9 <= x <= 15 else "#CFCDC9" for x in h["hour"]],
                customdata=h["reviews"],
                hovertemplate="%{x}:00 IST<br>%{y:.0%} complaints (%{customdata} reviews)<extra></extra>"))
            style_fig(fig, height=200, percent=True, y_title="Complaint share")
            fig.update_layout(showlegend=False, hovermode="closest", bargap=0.25)
            fig.update_xaxes(title=dict(text="Hour posted (IST), all days · blue = market hours", font=dict(color=MUTED)),
                             dtick=3)
            st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG, key="tr-market")

    if f.stars:
        top = f.stars[:6]
        with st.container(key="callout-pattern-stars"):
            s0 = top[0]
            st.markdown(f"**{s0.theme} complaints cost the rating the most.** Without them the average rating "
                        f"would be {s0.stars:.2f}★ higher; {top[1].theme} would add {top[1].stars:.2f}★.")
            st.markdown('<p class="muted">Combines how common a complaint is with how harsh it is, so it ranks '
                        'which problems are worth the most stars to fix.</p>', unsafe_allow_html=True)
            fig = go.Figure(go.Bar(
                x=[x.stars for x in reversed(top)], y=[x.theme for x in reversed(top)], orientation="h",
                marker_color=SERIES[0], customdata=[x.complaints for x in reversed(top)],
                text=[f"+{x.stars:.2f}★" for x in reversed(top)], textposition="outside",
                hovertemplate="%{y}: +%{x:.2f}★ without its %{customdata} complaints<extra></extra>"))
            style_fig(fig, height=230, y_title="")
            fig.update_layout(showlegend=False, hovermode="closest")
            fig.update_xaxes(title=dict(text="Stars gained if these complaints were gone", font=dict(color=MUTED)),
                             range=[0, max(x.stars for x in top) * 1.25])
            st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG, key="tr-stars")

    for t in f.together[:2]:
        with st.container(key=f"callout-pattern-{t.a}-{t.b}".replace(" ", "-").replace("&", "and")):
            st.markdown(f"**{t.a} and {t.b} complaints rise and fall in the same weeks.** "
                        f"Across {t.weeks} week-to-week changes they move together (rank correlation "
                        f"{t.rho:.2f}), more than chance would explain.")
            st.markdown("**So what:** they may share a cause, so a fix for one is worth checking against the "
                        "other. This shows they move together, not that one causes the other.")

    steady = [d for d in f.directions if d.significant]
    early = [d for d in f.directions if d.early_signal]
    with st.container(key="callout-pattern-direction"):
        if steady:
            parts = [f"{d.theme} {'rising' if d.per_week > 0 else 'falling'} (from about {d.start:.0f} to "
                     f"{d.end:.0f} complaints per 100 reviews)" for d in steady]
            st.markdown(f"**Steady long-term change:** {'; '.join(parts)}.")
        else:
            st.markdown("**No theme's complaints have risen or fallen steadily beyond chance.** Week-to-week "
                        "swings are bigger than any long-term drift so far.")
        if early:
            names = ", ".join(f"{d.theme} ({'rising' if d.per_week > 0 else 'falling'})" for d in early)
            st.markdown(f'<p class="muted">Early signals, not yet beyond chance once every theme is tested: '
                        f'{names}. Worth watching.</p>', unsafe_allow_html=True)

    with st.expander("How these are tested"):
        st.markdown(
            "- **Market hours**: reviews posted Monday to Friday, 9:15 to 15:30 IST, against all others; a "
            "chi-square test on complaint share (shown when p < 0.05).\n"
            "- **Rating cost**: the average rating with one theme's complaints left out, minus the actual "
            "average. Descriptive, no test.\n"
            "- **Move together**: rank correlation of week-to-week changes in complaints per 100 reviews, so two "
            "themes that both drift over months don't look linked. Every pair is tested, and p-values are "
            "Holm-corrected for that.\n"
            "- **Steady change**: Kendall's trend test on complaints per 100 reviews per theme, Holm-corrected "
            "across themes. The size is a straight-line fit.\n"
            "- Only weeks with full Play Store collection count. Correlation is not cause.")
