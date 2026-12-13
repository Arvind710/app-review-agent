from datetime import datetime

from .models import WeeklyNote

def _when(generated_at) -> str:
    """'13 Dec 2026, 10:40 UTC' from a datetime or ISO string; unchanged if unparseable."""
    try:
        dt = generated_at if isinstance(generated_at, datetime) else datetime.fromisoformat(str(generated_at))
    except ValueError:
        return str(generated_at)
    return f"{dt.day} {dt:%b %Y, %H:%M} UTC"


def dashboard_week_url(dashboard_url: str | None, iso_week: str) -> str | None:
    return f"{dashboard_url.rstrip('/')}/?week={iso_week}" if dashboard_url else None


def _vs_usual(s: dict) -> str:
    """How complaints compare with the theme's usual week; empty for notes made before baselines."""
    if "baseline" not in s:
        return ""
    base = s["baseline"]
    if base is None:
        return " · no baseline yet"
    if s.get("spike"):
        return f" · **complaints up {s['complaints'] / base:.1f}× on their usual ~{base:.0f} a week**" if base else " · **complaints new this week**"
    if base and s["complaints"] < 0.67 * base:
        return f" · complaints below their usual ~{base:.0f} a week"
    return f" · complaints about their usual ~{base:.0f} a week"


def _mood_line(m: dict) -> str:
    total = m.get("total") or 0
    if not total:
        return ""
    usual = m.get("usual_complaint_share")
    usual_txt = f" (usually {usual:.0%})" if usual is not None and m.get("status") != "no_baseline" else ""
    return (f"**{total} reviews · {m['avg_rating']:.1f}★ average · "
            f"{m['complaints'] / total:.0%} complaints{usual_txt}, {m['praise'] / total:.0%} praise**")


# The verdict that opens the headline; the numbers are on the line above it.
# Complaint share against its usual level, beyond chance only (select.WeekMood.status).
MOOD_SENTENCE = {
    "usual": "A normal week.",
    "above": "A worse week than usual.",
    "below": "A better week than usual.",
}


def mood_sentence(m: dict) -> str:
    """Written by code from the numbers, so the reader can check it: 'usual' unless
    the gap from the usual share is more than chance explains (select.WeekMood.status)."""
    return MOOD_SENTENCE.get(m.get("status") or "", "")


def _theme_line(theme: str, s: dict | None, is_pain: bool) -> str:
    if not s:
        return f"- **{theme}**"
    if "praise" not in s:  # notes from before the mood split
        return f"- **{theme}**: {s['complaints']} complaints (1–3★) of {s['total']} reviews this week{_vs_usual(s)}"
    pain = " · most complaints" if is_pain else ""
    vs = _vs_usual(s)
    # Normal weeks say nothing more (saves words); spikes, dips and "no baseline" are news
    vs = "" if "about their usual" in vs else vs
    return (f"- **{theme}** · {s['total']} reviews: {s['complaints']} complaints, "
            f"{s['praise']} praise{pain}{vs}")


def render_markdown(note: WeeklyNote, dashboard_url: str | None = None) -> str:
    """Render a WeeklyNote into the one-page Markdown pulse."""
    lines = [f"# {note.title}"]
    week_url = dashboard_week_url(dashboard_url, note.iso_week)
    if week_url:
        lines.append(f"Explore trends and the reviews behind this week → [Open the dashboard]({week_url})")
    lines.append("")

    if note.low_signal:
        lines += ["> **Note:** Low review volume this period. Signals may be noisy.", ""]

    lines.append("## This week")
    mood = _mood_line(note.mood)
    if mood:
        lines.append(mood)
    lines += [" ".join(x for x in (mood_sentence(note.mood), note.note_prose) if x), ""]

    if note.top_themes:
        lines.append("## Top themes")
        paired = len(note.quotes) == len(note.top_themes)
        for i, theme in enumerate(note.top_themes):
            lines.append(_theme_line(theme, note.theme_stats.get(theme), theme == note.biggest_pain))
            if paired:
                lines.append(f"> \"{note.quotes[i]}\"")
        lines.append("")
        if not paired and note.quotes:
            lines.append("## In their words")
            lines += [f"> \"{q}\"" for q in note.quotes]
            lines.append("")

    if note.pain_points:
        lines.append("## Top pain points and what to do")
        for i, action in enumerate(note.actions, 1):
            if i <= len(note.pain_points):
                p = note.pain_points[i - 1]
                lines.append(f"{i}. **{p.problem}** · {p.theme} · {len(p.review_ids)} reviews → {action.action}")
            else:
                lines.append(f"{i}. **[{action.theme_label}]** {action.action}")
        lines.append("")
    elif note.actions:
        lines.append("## Three action ideas")
        for i, action in enumerate(note.actions, 1):
            lines.append(f"{i}. **[{action.theme_label}]** {action.action}")
        lines.append("")

    if note.users_praise or note.users_ask:
        lines.append("## What users are saying")
        if note.users_praise:
            lines.append(f"- **Praise:** {note.users_praise}")
        if note.users_ask:
            lines.append(f"- **Questions and confusion:** {note.users_ask}")
        lines.append("")

    lines.append(f"*Generated {_when(note.generated_at)} by the App Review Analyst Agent · run {note.run_id}*")
    return "\n".join(lines)
