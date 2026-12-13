"""What the numbers say: tested patterns across all comparable weeks.

Each function returns a plain result the Trends page turns into one sentence.
A finding is shown only when it is beyond chance; where several things are
tested at once (every theme, every pair of themes) p-values are Holm-corrected,
so testing ten themes doesn't manufacture a "significant" one.

Inputs are plain DataFrames:
  reviews: review_id, iso_week, rating, review_date (UTC timestamp text)
  themes:  review_id, label
"""
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np
import pandas as pd
from scipy import stats

COMPLAINT_MAX = 3
ALPHA = 0.05
IST = pd.Timedelta(hours=5, minutes=30)
MARKET_OPEN, MARKET_CLOSE = 9 * 60 + 15, 15 * 60 + 30   # NSE/BSE, minutes after midnight IST
NOT_TOPICS = {"Unthemed", "Overall Satisfaction", "Other", "Uncategorized"}


def holm(pvalues: List[float]) -> List[float]:
    """Holm-adjusted p-values (same order as given)."""
    m = len(pvalues)
    order = np.argsort(pvalues)
    adj, running = [0.0] * m, 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        adj[i] = running
    return adj


# --- 1. Market hours ---------------------------------------------------------

@dataclass
class MarketHours:
    share_open: float          # complaint share of reviews posted while the market is open
    share_closed: float
    rating_open: float
    rating_closed: float
    n_open: int
    n_closed: int
    p: float
    weeks_higher: int          # weeks where the open-market share was higher
    weeks: int
    themes_up: List[str]       # themes that make up a larger part of complaints when open
    by_hour: pd.DataFrame      # hour (IST), reviews, complaint share

    @property
    def significant(self) -> bool:
        return self.p < ALPHA


def market_open(review_date: pd.Series) -> pd.Series:
    """Posted on a weekday between 9:15 and 15:30 IST (Indian market hours)."""
    t = pd.to_datetime(review_date, errors="coerce") + IST
    mins = t.dt.hour * 60 + t.dt.minute
    return (t.dt.dayofweek < 5) & (mins >= MARKET_OPEN) & (mins <= MARKET_CLOSE)


def market_hours(reviews: pd.DataFrame, themes: Optional[pd.DataFrame] = None,
                 min_n: int = 200) -> Optional[MarketHours]:
    r = reviews.dropna(subset=["rating", "review_date"]).copy()
    r["complaint"] = r["rating"] <= COMPLAINT_MAX
    r["open"] = market_open(r["review_date"])
    n_open, n_closed = int(r["open"].sum()), int((~r["open"]).sum())
    if n_open < min_n or n_closed < min_n:
        return None
    table = pd.crosstab(r["open"], r["complaint"])
    p = float(stats.chi2_contingency(table)[1])
    by_week = r.groupby(["iso_week", "open"])["complaint"].mean().unstack().dropna()
    themes_up: List[str] = []
    if themes is not None and len(themes):
        cm = r[r["complaint"]].merge(themes[["review_id", "label"]], on="review_id")
        cm = cm[~cm["label"].isin(NOT_TOPICS)]
        mix = pd.crosstab(cm["label"], cm["open"], normalize="columns")
        if True in mix and False in mix:
            gap = (mix[True] - mix[False]).sort_values(ascending=False)
            themes_up = [t for t, g in gap.items() if g >= 0.02][:2]
    hours = (pd.to_datetime(r["review_date"], errors="coerce") + IST).dt.hour
    by_hour = (r.assign(hour=hours).groupby("hour")["complaint"].agg(["size", "mean"])
               .rename(columns={"size": "reviews", "mean": "share"}).reset_index())
    return MarketHours(
        share_open=float(r.loc[r["open"], "complaint"].mean()),
        share_closed=float(r.loc[~r["open"], "complaint"].mean()),
        rating_open=float(r.loc[r["open"], "rating"].mean()),
        rating_closed=float(r.loc[~r["open"], "rating"].mean()),
        n_open=n_open, n_closed=n_closed, p=p,
        weeks_higher=int((by_week[True] > by_week[False]).sum()) if len(by_week) else 0,
        weeks=len(by_week), themes_up=themes_up, by_hour=by_hour,
    )


# --- 2. Where the stars go ---------------------------------------------------

@dataclass
class StarsLost:
    theme: str
    stars: float          # how much higher the average rating would be without this theme's complaints
    complaints: int


def stars_lost(reviews: pd.DataFrame, themes: pd.DataFrame) -> List[StarsLost]:
    """Per theme: the average rating with that theme's complaints left out, minus
    the actual average. A plain, additive way to rank which problems cost the
    most rating, combining how common a complaint is with how harsh it is."""
    r = reviews.dropna(subset=["rating"])
    if r.empty:
        return []
    avg = r["rating"].mean()
    m = r.merge(themes[["review_id", "label"]], on="review_id")
    out = []
    for label, g in m.groupby("label"):
        if label in NOT_TOPICS:
            continue
        ids = set(g.loc[g["rating"] <= COMPLAINT_MAX, "review_id"])
        if not ids:
            continue
        rest = r[~r["review_id"].isin(ids)]
        out.append(StarsLost(label, float(rest["rating"].mean() - avg), len(ids)))
    return sorted(out, key=lambda s: s.stars, reverse=True)


# --- 3. Long-term direction --------------------------------------------------

@dataclass
class Direction:
    theme: str
    per_week: float       # change in complaints per 100 reviews, each week
    start: float          # fitted level at the first and last week
    end: float
    p: float              # raw Mann-Kendall-style (Kendall tau) p-value
    p_adj: float          # Holm-adjusted across themes

    @property
    def significant(self) -> bool:
        return self.p_adj < ALPHA

    @property
    def early_signal(self) -> bool:
        return not self.significant and self.p < ALPHA


def complaint_rates(reviews: pd.DataFrame, themes: pd.DataFrame, weeks: List[str]) -> pd.DataFrame:
    """Complaints per 100 reviews, one row per week, one column per theme."""
    r = reviews[reviews["iso_week"].isin(weeks)]
    total = r.groupby("iso_week").size().reindex(weeks)
    cm = r[r["rating"] <= COMPLAINT_MAX].merge(themes[["review_id", "label"]], on="review_id")
    cm = cm[~cm["label"].isin(NOT_TOPICS)]
    counts = cm.groupby(["iso_week", "label"]).size().unstack(fill_value=0).reindex(weeks, fill_value=0)
    return counts.div(total, axis=0) * 100


def directions(rates: pd.DataFrame, min_weeks: int = 12) -> List[Direction]:
    if len(rates) < min_weeks:
        return []
    x = np.arange(len(rates))
    raw = []
    for label in rates.columns:
        y = rates[label].to_numpy(dtype=float)
        if np.allclose(y, y[0]):
            continue
        slope, intercept = np.polyfit(x, y, 1)
        p = float(stats.kendalltau(x, y).pvalue)
        raw.append((label, float(slope), float(intercept), p))
    adj = holm([t[3] for t in raw]) if raw else []
    out = [Direction(label, slope, intercept, intercept + slope * (len(x) - 1), p, pa)
           for (label, slope, intercept, p), pa in zip(raw, adj)]
    return sorted(out, key=lambda d: d.p)


# --- 4. Problems that move together -----------------------------------------

@dataclass
class Together:
    a: str
    b: str
    rho: float
    p_adj: float
    weeks: int


def move_together(rates: pd.DataFrame, min_weeks: int = 12) -> List[Together]:
    """Pairs of themes whose complaints rise and fall in the same weeks, beyond
    chance. Uses week-to-week changes, so two themes that both drift upward over
    months don't look linked."""
    d = rates.diff().dropna()
    if len(d) < min_weeks:
        return []
    labels = [c for c in d.columns if d[c].std() > 0]
    pairs = []
    for i, a in enumerate(labels):
        for b in labels[i + 1:]:
            rho, p = stats.spearmanr(d[a], d[b])
            if not np.isnan(rho):
                pairs.append((a, b, float(rho), float(p)))
    adj = holm([t[3] for t in pairs]) if pairs else []
    out = [Together(a, b, rho, pa, len(d)) for (a, b, rho, _), pa in zip(pairs, adj) if pa < ALPHA]
    return sorted(out, key=lambda t: t.p_adj)


@dataclass
class Findings:
    weeks: List[str] = field(default_factory=list)
    market: Optional[MarketHours] = None
    stars: List[StarsLost] = field(default_factory=list)
    directions: List[Direction] = field(default_factory=list)
    together: List[Together] = field(default_factory=list)


def findings(reviews: pd.DataFrame, themes: pd.DataFrame, weeks: List[str]) -> Findings:
    r = reviews[reviews["iso_week"].isin(weeks)]
    t = themes[themes["review_id"].isin(r["review_id"])]
    rates = complaint_rates(r, t, weeks) if len(r) else pd.DataFrame()
    return Findings(
        weeks=weeks,
        market=market_hours(r, t) if len(r) else None,
        stars=stars_lost(r, t),
        directions=directions(rates) if len(rates) else [],
        together=move_together(rates) if len(rates) else [],
    )


# --- 5. Which themes to chart by default -------------------------------------

@dataclass
class Pick:
    theme: str
    why: str      # "rose the most", "fell the most", "had the sharpest spike", "is the biggest"


def themes_worth_charting(rates: pd.DataFrame, k: int = 3, min_level: float = 2.0) -> List[Pick]:
    """The themes whose complaint lines tell a story a reader can see: the one
    that rose most and the one that fell most (they diverge), and the one with
    the sharpest one-week spike; topped up with the biggest themes. `rates` is
    complaints (a count or per 100 reviews), one row per week."""
    r = rates.dropna(how="all")
    if r.empty:
        return []
    level = r.mean()
    cand = [c for c in r.columns if c not in NOT_TOPICS and level.get(c, 0) >= min_level]
    picks: List[Pick] = []

    def add(theme, why):
        if theme and theme not in [p.theme for p in picks] and len(picks) < k:
            picks.append(Pick(theme, why))

    if len(r) >= 6 and cand:
        x = np.arange(len(r))
        slopes = {c: np.polyfit(x, r[c].fillna(r[c].mean()).to_numpy(float), 1)[0] for c in cand}
        up = max(slopes, key=slopes.get)
        down = min(slopes, key=slopes.get)
        if slopes[up] > 0:
            add(up, "rose the most")
        if slopes[down] < 0:
            add(down, "fell the most")

        def spike(c):
            s = r[c].dropna()
            spread = s.std() or 1.0
            return (s.max() - s.median()) / spread

        add(max(cand, key=spike), "had the sharpest spike")
    for c in level[cand].sort_values(ascending=False).index if cand else []:
        add(c, "is the biggest")
    return picks
