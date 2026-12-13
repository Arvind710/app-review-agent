"""Shared UI components and helpers (design §9, D1)."""
import logging
import time
from contextlib import contextmanager

import streamlit as st
from dashboard.guards import Guarded, GuardState

def render_guarded(guarded: Guarded, formatter_func=None, default_label="N/A"):
    """
    Renders a guarded metric into a Streamlit element.
    If OK, uses formatter_func if provided, or str(value).
    If LOW_SIGNAL, TOO_SMALL, UNRATED, NOT_RECORDED, it returns appropriate placeholder text.
    """
    if guarded.state == GuardState.OK:
        return formatter_func(guarded.value) if formatter_func else str(guarded.value)
    elif guarded.state == GuardState.LOW_SIGNAL:
        return "⚠ Low Signal"
    elif guarded.state == GuardState.TOO_SMALL:
        return "N too small"
    elif guarded.state == GuardState.TOO_EARLY:
        return "Too early"
    elif guarded.state == GuardState.UNRATED:
        return "Unrated"
    elif guarded.state == GuardState.NOT_RECORDED:
        return "Not recorded"
    else:
        return default_label

def add_hatched_background(fig):
    """
    Adds hatched background to a Plotly figure to denote low signal bands.
    """
    # This is a stub for adding hatched patterns in plotly
    fig.update_layout(
        plot_bgcolor="rgba(240, 240, 240, 0.5)", 
    )
    return fig

def add_release_markers(fig, releases: list):
    """
    Adds vertical lines and annotations for releases.
    """
    for release in releases:
        fig.add_vline(x=release['date'], line_dash="dash", line_color="green", annotation_text=release['version'])
    return fig

def status_color(level: str):
    """Semantic color mapping for rule levels."""
    return {
        "crit": "red",
        "warn": "orange",
        "info": "blue",
        "good": "green"
    }.get(level, "gray")

logger = logging.getLogger(__name__)

@contextmanager
def measure_time(label="Operation"):
    """Timing context manager to log render times (design §13)."""
    start = time.perf_counter()
    yield
    elapsed = time.perf_counter() - start
    logger.info(f"{label} took {elapsed:.4f}s")

def render_skeleton(height_px: int = 100):
    """Renders a skeleton loader instead of D1-era spinners."""
    st.markdown(
        f"""
        <div style="animation: pulse 2s cubic-bezier(0.4, 0, 0.6, 1) infinite; 
                    background-color: #f3f4f6; height: {height_px}px; border-radius: 8px;">
        </div>
        <style>
        @keyframes pulse {{
          0%, 100% {{ opacity: 1; }}
          50% {{ opacity: .5; }}
        }}
        </style>
        """, 
        unsafe_allow_html=True
    )

def render_empty_state(message: str, unlock_copy: str = ""):
    """Renders an empty state, possibly with cold-start unlock copy."""
    st.info(f"**{message}**\n\n{unlock_copy}")

def render_dq_banner(dq_results: dict):
    """Renders the DQ banner if any contracts fail."""
    failed = [k for k, v in dq_results.items() if not v]
    if failed:
        st.error(f"**Data Quality Warning**: The following contracts failed: {', '.join(failed)}")


# --- Redesign: Notion-like look, shared by every page --------------------------
import os  # noqa: E402

# Validated categorical palette (dataviz skill, references/palette.md), light
# surface. A theme keeps its colour on every chart: colour follows the entity,
# never its rank (see theme_colors).
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK = "#37352F"
MUTED = "#787774"
GRID = "#EDEDEC"
CRITICAL = "#dc3c3d"   # status only, always with a label
GOOD = "#0aac23"       # status only, always with a label

STATUS = {
    "spike": ("Spike", "🔺", "Complaints are ≥1.5× this theme's usual week"),
    "normal": ("Usual level", "•", "Within the theme's usual range"),
    "below": ("Below usual", "▾", "Fewer complaints than the theme's usual week"),
    "no_baseline": ("No baseline yet", "◦", "Fewer than 4 complete earlier weeks to compare with"),
    "unknown": ("", "", ""),
}


def editable() -> bool:
    """Write controls (status updates, exports, re-linking) appear only in a
    private copy run with DASHBOARD_EDITABLE=1. The public demo is read-only:
    anyone can open it, and its writes would vanish on the next restart."""
    return os.getenv("DASHBOARD_EDITABLE") == "1"


def inject_css() -> None:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
        html, body, [class*="css"], .stMarkdown, .stText, button, input, textarea, select {
            font-family: Inter, ui-sans-serif, -apple-system, "Segoe UI", Helvetica, Arial, sans-serif !important;
        }
        .block-container { max-width: 980px; padding-top: 2.2rem; padding-bottom: 4rem; }
        h1 { font-weight: 700 !important; letter-spacing: -0.02em; font-size: 2.1rem !important; }
        h2 { font-weight: 600 !important; letter-spacing: -0.01em; font-size: 1.35rem !important; margin-top: 1.6rem !important; }
        h3 { font-weight: 600 !important; font-size: 1.1rem !important; }
        p, li { line-height: 1.6; }
        hr { border-color: #EDEDEC !important; }
        /* Hide Streamlit chrome */
        #MainMenu, footer, [data-testid="stDecoration"], [data-testid="stStatusWidget"],
        .stDeployButton, [data-testid="stAppDeployButton"] { display: none !important; visibility: hidden; }
        header[data-testid="stHeader"] { background: transparent; }
        /* Sidebar like Notion's */
        [data-testid="stSidebar"] { border-right: 1px solid #EDEDEC; }
        /* Always open: no collapse button */
        [data-testid="stSidebarCollapseButton"], [data-testid="stSidebarHeader"] button { display: none !important; }
        [data-testid="stSidebar"] [data-testid="stPageLink"] a { padding: 0.15rem 0.4rem; }
        [data-testid="stSidebarNav"] a span { font-size: 0.95rem; }
        /* Callouts: any container whose key starts with "callout" */
        [class*="st-key-callout"] {
            background: #F7F7F5; border-radius: 8px; padding: 16px 18px 10px 18px;
        }
        [class*="st-key-callout-spike"] { background: #FDEBEC; }
        [class*="st-key-callout-info"] { background: #E7F3F8; }
        [class*="st-key-callout-pain"] { border-left: 3px solid #dc3c3d; border-radius: 4px 8px 8px 4px; }
        /* Metric cards */
        [data-testid="stMetric"] { background: #FFFFFF; border: 1px solid #EDEDEC; border-radius: 8px; padding: 12px 14px; }
        [data-testid="stMetricLabel"] p { color: #787774; font-weight: 500; }
        /* Expanders as Notion toggles */
        [data-testid="stExpander"] details { border: none !important; }
        [data-testid="stExpander"] summary { padding-left: 0 !important; color: #37352F; }
        .muted { color: #787774; font-size: 0.92rem; }
        .pill { display: inline-block; padding: 1px 8px; border-radius: 4px; font-size: 0.8rem;
                font-weight: 500; background: #EDEDEC; color: #37352F; margin-left: 6px; }
        .pill-spike { background: #FBD7D8; color: #9F2B2C; }
        .pill-below { background: #DDF0E0; color: #1C6B2A; }
        .plain-table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
        .plain-table th { text-align: left; color: #787774; font-weight: 500; border-bottom: 1px solid #EDEDEC;
                          padding: 6px 8px; position: sticky; top: 0; background: #FFFFFF; }
        .plain-table td { border-bottom: 1px solid #F1F1EF; padding: 6px 8px; vertical-align: top; }
        .quote { border-left: 3px solid #D3D3D1; padding: 2px 0 2px 12px; color: #4B4A47; font-style: italic; margin: 8px 0; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def status_pill(status: str) -> str:
    label, icon, _ = STATUS.get(status, STATUS["unknown"])
    if not label:
        return ""
    cls = {"spike": "pill pill-spike", "below": "pill pill-below"}.get(status, "pill")
    return f'<span class="{cls}" title="{STATUS[status][2]}">{icon} {label}</span>'


def theme_colors(themes) -> dict:
    """A stable colour per theme name: alphabetical order, so a theme never
    changes colour when filters change which themes are shown. Never cycled:
    past the palette's length, themes are grey."""
    return {t: SERIES[i] if i < len(SERIES) else "#A5A39E" for i, t in enumerate(sorted(set(themes)))}


def style_fig(fig, height: int = 280, y_title: str = "", percent: bool = False):
    """Quiet axes and grid, hover on, no toolbar clutter."""
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=8, b=8),
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        font=dict(family="Inter, sans-serif", size=12, color=INK),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
        showlegend=True,
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, tickfont=dict(color=MUTED), tickangle=0, nticks=10)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, tickfont=dict(color=MUTED),
                     title=dict(text=y_title, font=dict(color=MUTED, size=12)),
                     tickformat=".0%" if percent else None, rangemode="tozero")
    return fig


PLOTLY_CONFIG = {"displayModeBar": False}
