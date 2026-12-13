"""Rules engine core (design §8, D1)."""
import uuid
import datetime
import json
from dataclasses import dataclass
from typing import List

from dashboard.config import load_config, UNTHEMED_LABELS
from dashboard.db import ReadOnlyDB, GuardedWriter
from dashboard.metrics import Metrics
from dashboard.guards import GuardState

@dataclass
class Card:
    rule_id: str
    theme_id: str
    rank_score: float
    title: str
    description: str
    level: str # 'crit', 'warn', 'info', 'good'
    
class MetricsContext:
    def __init__(self, db: ReadOnlyDB, iso_week: str):
        self.db = db
        self.iso_week = iso_week
        self.metrics = Metrics(db)
        self.cfg = load_config()

class Rule:
    rule_id: str
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        raise NotImplementedError

class RuleNew(Rule):
    rule_id = "R-NEW"
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        cards = []
        themes = ctx.db.query("SELECT DISTINCT theme_id, label FROM v_theme_week WHERE iso_week = ?", [ctx.iso_week])
        for t in themes:
            theme_id = t["theme_id"]
            label = t["label"]
            if label in UNTHEMED_LABELS:
                continue  # residue is coverage bookkeeping, never an alert

            m12 = ctx.metrics.m12_theme_age(theme_id, ctx.iso_week)
            if not m12 or m12.value != 0:
                continue
                
            m08 = ctx.metrics.m08_theme_share(theme_id, ctx.iso_week)
            if m08 and m08.value >= 8.0:
                sev = ctx.metrics.m09_theme_severity(theme_id, ctx.iso_week)
                r = 5.0 - (sev.value * 4.0) if (sev and sev.value is not None) else 0.0
                
                cards.append(Card(
                    rule_id=self.rule_id,
                    theme_id=theme_id,
                    rank_score=m08.value * 100,
                    title=f"New theme: {label}",
                    description=f"New theme {label} at {m08.value:.1f}% of reviews (avg ★{r:.1f}). Review member quotes; consider an action.",
                    level="warn"
                ))
        return cards

class RuleAccel(Rule):
    rule_id = "R-ACCEL"
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        cards = []
        themes = ctx.db.query("SELECT DISTINCT theme_id, label FROM v_theme_week WHERE iso_week = ?", [ctx.iso_week])
        for t in themes:
            theme_id = t["theme_id"]
            label = t["label"]
            if label in UNTHEMED_LABELS:
                continue  # residue is coverage bookkeeping, never an alert

            m10 = ctx.metrics.m10_theme_trend(theme_id, ctx.iso_week)
            m09 = ctx.metrics.m09_theme_severity(theme_id, ctx.iso_week)
            row = ctx.db.one("SELECT COUNT(*) as n FROM v_theme_week WHERE theme_id = ? AND iso_week = ?", [theme_id, ctx.iso_week])
            size = row['n'] if row else 0
            
            if m10 and m10.value and m10.value >= 1.5 and m09 and m09.value is not None and m09.value >= 0.5 and size >= 10:
                r = 5.0 - (m09.value * 4.0)
                cards.append(Card(
                    rule_id=self.rule_id,
                    theme_id=theme_id,
                    rank_score=m10.value * m09.value * 1000,
                    title=f"Accelerating pain: {label}",
                    description=f"{label} grew {m10.value:.1f}x vs its 4-week baseline with avg ★{r:.1f}. Consider taking action.",
                    level="crit"
                ))
        return cards

class RuleVol(Rule):
    rule_id = "R-VOL"
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        cards = []
        m01 = ctx.metrics.m01_volume(ctx.iso_week)
        m01b = ctx.metrics.m01b_volume_baseline(ctx.iso_week)
        
        if m01b and m01b.value and m01b.value > 0:
            ratio = m01 / m01b.value
            if ratio > 2.5 or ratio < 0.4:
                cards.append(Card(
                    rule_id=self.rule_id,
                    theme_id="-",
                    rank_score=abs(ratio - 1.0) * 1000,
                    title="Volume anomaly",
                    description=f"Review volume {ratio:.1f}x baseline — check for a store feature, incident, or press.",
                    level="info"
                ))
        return cards

class RuleCov(Rule):
    rule_id = "R-COV"
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        cards = []
        m23 = ctx.metrics.m23_source_coverage(ctx.iso_week)
        if m23 and m23.value and m23.value >= 2:
            cards.append(Card(
                rule_id=self.rule_id,
                theme_id="-",
                rank_score=m23.value * 100,
                title="Coverage gap",
                description=f"No Play Store data for {m23.value} weeks — trends are App-Store-only. Drop an export or fix ingestion.",
                level="info"
            ))
        return cards

class RuleReg(Rule):
    rule_id = "R-REG"
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        cards = []
        # Stub for R-REG
        return cards

class RuleStale(Rule):
    rule_id = "R-STALE"
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        cards = []
        # Stub for R-STALE
        return cards

class RuleRecov(Rule):
    rule_id = "R-RECOV"
    
    def evaluate(self, ctx: MetricsContext) -> List[Card]:
        cards = []
        # Stub for R-RECOV
        return cards


def _canonical_id(db: ReadOnlyDB, theme_id: str) -> str:
    """Weekly runs mint fresh theme_ids, so cooldown checks and stored recs
    must use the canonical id or they never match across weeks."""
    if theme_id == "-":
        return "-"
    row = db.one("SELECT canonical_theme_id FROM theme_lineage WHERE theme_id = ?", [theme_id])
    return row["canonical_theme_id"] if row else theme_id


def run_rules(db_path: str, iso_week: str):
    db = ReadOnlyDB(db_path)
    ctx = MetricsContext(db, iso_week)
    
    vol = ctx.metrics.m01_volume(iso_week)
    pipeline_flag_row = db.one("SELECT low_signal FROM runs WHERE run_id = (SELECT run_id FROM v_canonical_run WHERE iso_week = ?)", [iso_week])
    pipeline_flag = pipeline_flag_row[0] if pipeline_flag_row else False
    
    from dashboard.guards import check_low_signal
    is_low = check_low_signal(pipeline_flag, vol)
    
    cards: List[Card] = []
    
    if is_low.state == GuardState.LOW_SIGNAL:
        pass # low signal => zero cards
    else:
        rules = [RuleNew(), RuleAccel(), RuleVol(), RuleCov(), RuleReg(), RuleStale(), RuleRecov()]
        for r in rules:
            cards.extend(r.evaluate(ctx))
            
    cooldown_cutoff = (datetime.datetime.utcnow() - datetime.timedelta(weeks=ctx.cfg.dismiss_cooldown_weeks)).isoformat()
    
    active_cards = []
    for c in cards:
        c.theme_id = _canonical_id(db, c.theme_id)
        dismissed = db.one(
            "SELECT 1 FROM recommendations WHERE rule_id = ? AND canonical_theme_id = ? AND status = 'dismissed' AND created_at > ?",
            [c.rule_id, c.theme_id, cooldown_cutoff]
        )
        if not dismissed:
            active_cards.append(c)
            
    # R-QUIET: Fire if no crit or warn cards exist this week.
    # Low-signal weeks stay fully silent (design §7.2) — "all clear" would be
    # a false claim when there wasn't enough data to evaluate.
    has_crit_warn = any(c.level in ("crit", "warn") for c in active_cards)
    if is_low.state != GuardState.LOW_SIGNAL and not has_crit_warn:
        active_cards.append(Card(
            rule_id="R-QUIET",
            theme_id="-",
            rank_score=1.0,
            title="All clear",
            description="No critical or warning alerts this week.",
            level="good"
        ))
            
    def rank_sort(c: Card):
        levels = {"crit": 4, "warn": 3, "info": 2, "good": 1}
        return (levels.get(c.level, 0), c.rank_score)
        
    active_cards.sort(key=rank_sort, reverse=True)
    active_cards = active_cards[:ctx.cfg.alert_budget]
    
    if active_cards:
        run_row = db.one("SELECT run_id FROM v_canonical_run WHERE iso_week = ?", [iso_week])
        if run_row:
            run_id = run_row['run_id']
            with GuardedWriter(db_path, scope="postrun") as writer:
                for c in active_cards:
                    rec_id = str(uuid.uuid4())
                    now = datetime.datetime.utcnow().isoformat()
                    payload = json.dumps({"title": c.title, "desc": c.description, "level": c.level})
                    writer.execute(
                        """
                        INSERT OR IGNORE INTO recommendations 
                        (rec_id, iso_week, run_id, rule_id, canonical_theme_id, payload_json, status, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, 'new', ?)
                        """,
                        [rec_id, iso_week, run_id, c.rule_id, c.theme_id, payload, now]
                    )
