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
    line = (f"**{total} reviews · {m['avg_rating']:.1f}★ average · "
            f"{m['complaints'] / total:.0%} complaints, {m['praise'] / total:.0%} praise**")
    prev = m.get("prev_complaint_share")
    if prev is not None:
        line += f" (complaints {prev:.0%} last week)"
    return line


def _theme_line(theme: str, s: dict | None, is_pain: bool) -> str:
    if not s:
        return f"- **{theme}**"
    if "praise" not in s:  # notes from before the mood split
        return f"- **{theme}**: {s['complaints']} complaints (1–3★) of {s['total']} reviews this week{_vs_usual(s)}"
    pain = " · biggest pain" if is_pain else ""
    return (f"- **{theme}** · {s['total']} reviews: {s['complaints']} complaints, "
            f"{s['praise']} praise{pain}{_vs_usual(s)}")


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
    lines += [note.note_prose, ""]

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

    if note.actions:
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
