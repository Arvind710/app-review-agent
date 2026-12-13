from .models import WeeklyNote

def render_markdown(note: WeeklyNote) -> str:
    """Render a WeeklyNote into a Markdown string."""
    lines = []
    
    # Title
    lines.append(f"# {note.title}")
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
    lines.append("---")
    lines.append(f"*Generated at: {note.generated_at} | Run ID: {note.run_id}*")
    
    return "\n".join(lines)
