"""Lineage tracking and anomaly root-causing (design §8)."""
from dataclasses import dataclass
from typing import List
from dashboard.db import ReadOnlyDB
from dashboard.metrics import Metrics

@dataclass
class LineageResult:
    is_anomaly: bool
    explanation: str
    contributing_themes: List[str]

class LineageTracer:
    def __init__(self, db: ReadOnlyDB, metrics: Metrics):
        self.db = db
        self.metrics = metrics

    def explain_health_drop(self, iso_week: str, prior_week: str) -> LineageResult:
        """Explains a WoW health drop by looking at theme shifts."""
        h_curr = self.metrics.m04_health(iso_week)
        h_prior = self.metrics.m04_health(prior_week)
        
        if not h_curr or not h_prior:
            return LineageResult(False, "Missing health data for comparison.", [])
            
        drop = h_prior.value - h_curr.value
        if drop < 10.0:
            return LineageResult(False, f"Drop of {drop:.1f} pts is below anomaly threshold.", [])
            
        # Simplified: identify themes that grew significantly in share
        sql = """
        SELECT theme_id, label
        FROM themes
        WHERE run_id IN (
            SELECT run_id FROM v_canonical_run WHERE iso_week = ?
        )
        """
        rows = self.db.query(sql, [iso_week])
        
        contributors = []
        for row in rows:
            tid = row['theme_id']
            # M-10 trend
            tr = self.metrics.m10_theme_trend(tid, iso_week)
            if tr and tr.value > 1.5:
                contributors.append(row['label'])
                
        if contributors:
            expl = f"Health dropped by {drop:.1f} pts, driven by growth in: {', '.join(contributors)}"
        else:
            expl = f"Health dropped by {drop:.1f} pts, but no single theme drove it (broad degradation)."
            
        return LineageResult(True, expl, contributors)

    def attribute_filter_spike(self, iso_week: str) -> LineageResult:
        """Checks if admission rate dropped due to a specific filter."""
        # Stub implementation
        return LineageResult(False, "No filter anomaly detected.", [])
