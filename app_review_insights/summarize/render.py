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


def render_markdown(note: WeeklyNote, dashboard_url: str | None = None) -> str:
    """Render a WeeklyNote into a Markdown string."""
    lines = []
    
    # Title
    lines.append(f"# {note.title}")
    week_url = dashboard_week_url(dashboard_url, note.iso_week)
    if week_url:
        lines.append(f"Explore trends and the reviews behind this week → [Open the dashboard]({week_url})")
    lines.append("")
    
    # Metadata / Caveats
    if note.low_signal:
        lines.append("> **Note:** Low review volume this period. Signals may be noisy.")
        lines.append("")
        
    # Note Prose
    lines.append("## Pulse Summary")
    lines.append(note.note_prose)
    lines.append("")
    
    # Top Themes
    if note.top_themes:
        lines.append("## Top Themes")
        for theme in note.top_themes:
            s = note.theme_stats.get(theme)
            if s:
                lines.append(f"- **{theme}**: {s['complaints']} complaints (1–3★) of {s['total']} reviews")
            else:
                lines.append(f"- **{theme}**")
        lines.append("")
        
    # Actions
    if note.actions:
        lines.append("## Recommended Actions")
        for i, action in enumerate(note.actions, 1):
            lines.append(f"{i}. **[{action.theme_label}]** {action.action}")
        lines.append("")
        
    # Verbatim Quotes
    if note.quotes:
        lines.append("## Voice of the Customer")
        for quote in note.quotes:
            lines.append(f"> \"{quote}\"")
        lines.append("")
        
    # Footer
    lines.append(f"*Generated {_when(note.generated_at)} by the App Review Analyst Agent · run {note.run_id}*")
    
    return "\n".join(lines)
