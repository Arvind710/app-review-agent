"""Dashboard configuration (implementationplan §1.1).

All thresholds live under a `dashboard:` key in the same config.yaml the pipeline
uses — one tuning surface (design §7.2). Everything has a default so the dashboard
runs with no config file at all.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Tuple

import yaml

# Residual buckets from the pipeline: reviews that matched no theme. Shown as
# coverage, never ranked or alerted on. Older labels kept for historical runs.
UNTHEMED_LABELS = {"Unthemed", "Emergent Topic", "General Feedback"}


@dataclass
class DashboardConfig:
    db_path: str = "app_review_insights.db"

    # Guards (design §7.1 / §7.2)
    low_signal_week_n: int = 30          # weekly low-signal; pipeline window flag is separate (50)
    min_trend_observations: int = 2
    min_theme_size_for_trend: int = 5
    min_version_rated: int = 20
    min_theme_in_version: int = 5
    min_pct_denominator: int = 10
    trend_clamp: Tuple[float, float] = (0.25, 4.0)
    theme_coverage_warn: float = 0.80

    # Lineage (design §6)
    lineage_sim_threshold: float = 0.85
    lineage_margin: float = 0.10
    lineage_filler_tokens: List[str] = field(
        default_factory=lambda: ["issue", "problem", "experience"]
    )
    lineage_lookback_weeks: int = 8

    # Rules (D1+; defaults recorded now so config is one surface)
    alert_budget: int = 5
    dismiss_cooldown_weeks: int = 2


def load_config(config_path: str = "config.yaml") -> DashboardConfig:
    cfg = DashboardConfig()
    if os.path.exists(config_path):
        with open(config_path, "r") as f:
            raw = yaml.safe_load(f) or {}
        section = raw.get("dashboard") or {}
        for key, value in section.items():
            if hasattr(cfg, key):
                setattr(cfg, key, value)
    if os.environ.get("DASHBOARD_DB"):
        cfg.db_path = os.environ["DASHBOARD_DB"]
    # Hosted deploys (e.g. Streamlit Cloud) clone the repo without the live
    # pipeline DB (gitignored); fall back to the committed scrubbed snapshot.
    if not os.path.exists(cfg.db_path):
        snapshot = os.path.join(
            os.path.dirname(__file__), "..", "data", "dashboard_snapshot.db"
        )
        if os.path.exists(snapshot):
            cfg.db_path = os.path.abspath(snapshot)
    return cfg


# Public links shown in the app. The pulse Doc is view-only for anyone with the
# link; nothing here grants write access to anything.
PUBLIC_LINKS = {
    "pulse_doc": "https://docs.google.com/document/d/19_GAxeHcMSgWSvopYUb6wqC1Ni5jALdL_s3N5rPJSQo/edit",
    "github": "https://github.com/Arvind710/app-review-agent",
    "mcp_server": "https://github.com/Arvind710/google-workspace-mcp-server",
}
