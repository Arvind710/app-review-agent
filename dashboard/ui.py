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
