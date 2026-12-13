"""Plain-language data for the redesigned pages: weeks, coverage, themes, the stored pulse note.

Everything here is a pure read over the snapshot DB, so it is easy to test and
the pages stay thin. Counting rules match the pipeline's pulse:
- a complaint is a review rated 1-3 stars;
- a week's numbers come from that week's own reviews in its canonical run;
- a week is "complete" only if its Play Store collection is (>= 50 Play Store
  reviews; the Play Store is ~93% of volume). Incomplete weeks are shown, but
  marked, and left out of comparisons.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional

from dashboard.config import UNTHEMED_LABELS
from dashboard.db import ReadOnlyDB

COMPLAINT_MAX_RATING = 3
MIN_PLAY_REVIEWS = 50
TRACKED_SOURCES = ("app_store_in", "play_store_in")
_SRC = "source IN ('app_store_in', 'play_store_in')"


# --- weeks -------------------------------------------------------------------

def week_monday(iso_week: str) -> date:
    return date.fromisocalendar(int(iso_week[:4]), int(iso_week.split("W")[1]), 1)


def week_range_label(iso_week: str) -> str:
    """'7–13 Dec 2026', or '28 Sep – 4 Oct 2026' across months."""
    mon = week_monday(iso_week)
    sun = mon + timedelta(days=6)
    if mon.month == sun.month:
        return f"{mon.day}–{sun.day} {sun:%b %Y}"
    if mon.year == sun.year:
        return f"{mon.day} {mon:%b} – {sun.day} {sun:%b %Y}"
    return f"{mon.day} {mon:%b %Y} – {sun.day} {sun:%b %Y}"


def week_span(first: str, last: str) -> List[str]:
    """Every ISO week from first to last inclusive, so charts keep empty slots for gaps."""
    out, d = [], week_monday(first)
    while d <= week_monday(last):
        y, n, _ = d.isocalendar()
        out.append(f"{y}-W{n:02d}")
        d += timedelta(weeks=1)
    return out


def week_short(iso_week: str) -> str:
    """'7 Dec': the Monday a week starts, for chart axes."""
    mon = week_monday(iso_week)
    return f"{mon.day} {mon:%b}"


@dataclass
class WeekCoverage:
    iso_week: str
    play: int
    app_store: int

    @property
    def total(self) -> int:
        return self.play + self.app_store

    @property
    def complete(self) -> bool:
        return self.play >= MIN_PLAY_REVIEWS

    @property
    def note(self) -> Optional[str]:
        """Why this week's numbers are partial, in words; None if complete."""
        if self.total == 0:
            return "No reviews were collected for this week."
        if not self.complete:
            return (f"Play Store reviews weren't collected for this week, so its numbers "
                    f"cover only {self.total} App Store reviews and aren't comparable with other weeks.")
        return None


def coverage_by_week(db: ReadOnlyDB) -> Dict[str, WeekCoverage]:
    rows = db.query(
        f"""SELECT iso_week,
                   SUM(source = 'play_store_in') AS play,
                   SUM(source = 'app_store_in') AS app_store
            FROM reviews WHERE {_SRC} AND iso_week IS NOT NULL GROUP BY iso_week"""
    )
    return {r["iso_week"]: WeekCoverage(r["iso_week"], r["play"] or 0, r["app_store"] or 0) for r in rows}


def week_options(db: ReadOnlyDB) -> List[str]:
    """Weeks with a finished pulse run, newest first."""
    rows = db.query("SELECT iso_week FROM v_canonical_run ORDER BY iso_week DESC")
    return [r["iso_week"] for r in rows]


def default_week(db: ReadOnlyDB, weeks: List[str]) -> Optional[str]:
    """Newest week with complete collection; else the newest week."""
    cov = coverage_by_week(db)
    for w in weeks:
        if w in cov and cov[w].complete:
            return w
    return weeks[0] if weeks else None


def previous_complete_week(db: ReadOnlyDB, iso_week: str) -> Optional[str]:
    cov = coverage_by_week(db)
    earlier = sorted((w for w, c in cov.items() if w < iso_week and c.complete), reverse=True)
    return earlier[0] if earlier else None


# --- weekly numbers ----------------------------------------------------------

@dataclass
class WeekSummary:
    iso_week: str
    reviews: int
    avg_rating: Optional[float]
    complaints: int

    @property
    def complaint_share(self) -> Optional[float]:
        return self.complaints / self.reviews if self.reviews else None


def week_summary(db: ReadOnlyDB, iso_week: str) -> WeekSummary:
    r = db.one(
        f"""SELECT COUNT(*) AS n, AVG(rating) AS avg,
                   SUM(CASE WHEN rating <= {COMPLAINT_MAX_RATING} THEN 1 ELSE 0 END) AS c
            FROM reviews WHERE {_SRC} AND iso_week = ?""",
        [iso_week],
    )
    return WeekSummary(iso_week, r["n"] or 0, r["avg"], r["c"] or 0)


def weekly_overview(db: ReadOnlyDB) -> List[dict]:
    """One row per week with reviews: totals, rating, complaint share, completeness."""
    cov = coverage_by_week(db)
    rows = db.query(
        f"""SELECT iso_week, COUNT(*) AS reviews, AVG(rating) AS avg_rating,
                   SUM(CASE WHEN rating <= {COMPLAINT_MAX_RATING} THEN 1 ELSE 0 END) AS complaints
            FROM reviews WHERE {_SRC} AND iso_week IS NOT NULL
            GROUP BY iso_week ORDER BY iso_week"""
    )
    out = []
    for r in rows:
        c = cov.get(r["iso_week"])
        out.append({
            "iso_week": r["iso_week"],
            "reviews": r["reviews"],
            "avg_rating": r["avg_rating"],
            "complaints": r["complaints"],
            "complaint_share": r["complaints"] / r["reviews"] if r["reviews"] else None,
            "complete": bool(c and c.complete),
        })
    return out


def theme_table(db: ReadOnlyDB, iso_week: str) -> List[dict]:
    """This week's themes (residual buckets excluded), most complaints first."""
    rows = db.query(
        f"""SELECT tw.label AS theme, COUNT(DISTINCT tw.review_id) AS reviews,
                   COUNT(DISTINCT CASE WHEN r.rating <= {COMPLAINT_MAX_RATING} THEN tw.review_id END) AS complaints
            FROM v_theme_week tw JOIN reviews r ON r.review_id = tw.review_id
            WHERE tw.iso_week = ? GROUP BY tw.label""",
        [iso_week],
    )
    out = [dict(r) for r in rows if r["theme"] not in UNTHEMED_LABELS]
    out.sort(key=lambda r: (-r["complaints"], -r["reviews"], r["theme"]))
    return out


def unthemed_count(db: ReadOnlyDB, iso_week: str) -> int:
    labels = list(UNTHEMED_LABELS)
    r = db.one(
        f"SELECT COUNT(DISTINCT review_id) AS n FROM v_theme_week WHERE iso_week = ? "
        f"AND label IN ({','.join('?' * len(labels))})",
        [iso_week, *labels],
    )
    return r["n"] if r else 0


def theme_complaints_by_week(db: ReadOnlyDB) -> List[dict]:
    """Complaints per theme per week, for every week with a canonical run."""
    rows = db.query(
        f"""SELECT tw.iso_week, tw.label AS theme,
                   COUNT(DISTINCT CASE WHEN r.rating <= {COMPLAINT_MAX_RATING} THEN tw.review_id END) AS complaints,
                   COUNT(DISTINCT tw.review_id) AS reviews
            FROM v_theme_week tw JOIN reviews r ON r.review_id = tw.review_id
            GROUP BY tw.iso_week, tw.label ORDER BY tw.iso_week"""
    )
    return [dict(r) for r in rows if r["theme"] not in UNTHEMED_LABELS]


# --- the stored pulse note ---------------------------------------------------

@dataclass
class PainPoint:
    theme: str
    detail: str = ""          # "21 complaints (1–3★) of 33 reviews this week · about its usual ~16 a week"
    complaints: Optional[int] = None
    reviews: Optional[int] = None
    status: str = "unknown"   # spike | normal | below | no_baseline | unknown (older notes)
    action: Optional[str] = None
    quote: Optional[str] = None


@dataclass
class PulseNote:
    iso_week: str
    summary: str = ""
    pain_points: List[PainPoint] = field(default_factory=list)
    generated: Optional[str] = None
    low_signal: bool = False


_THEME_LINE = re.compile(r"^- \*\*(.+?)\*\*(?::\s*(.*))?$")
_ACTION_LINE = re.compile(r"^\d+\.\s+\*\*\[(.+?)\]\*\*\s*(.*)$")
_COUNTS = re.compile(r"(\d+) complaints \(1–3★\) of (\d+) reviews")


def _status(detail: str) -> str:
    d = detail.lower()
    if "up " in d and "×" in d or "new this week" in d:
        return "spike"
    if "below its usual" in d:
        return "below"
    if "about its usual" in d:
        return "normal"
    if "no baseline" in d:
        return "no_baseline"
    return "unknown"


def parse_note(markdown: str, iso_week: str) -> PulseNote:
    """Read the pulse note the pipeline rendered (summarize/render.py) back into parts."""
    note = PulseNote(iso_week=iso_week)
    section, summary, quotes, actions = None, [], [], {}
    for raw in markdown.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        if not line or line.startswith("# "):
            continue
        if line.startswith("*Generated"):
            note.generated = line.strip("*")
            continue
        if "low review volume" in line.lower():
            note.low_signal = True
            continue
        if section == "pulse summary":
            summary.append(line)
        elif section == "top themes" and (m := _THEME_LINE.match(line)):
            detail = (m.group(2) or "").replace("**", "")
            counts = _COUNTS.search(detail)
            note.pain_points.append(PainPoint(
                theme=m.group(1), detail=detail, status=_status(detail),
                complaints=int(counts.group(1)) if counts else None,
                reviews=int(counts.group(2)) if counts else None,
            ))
        elif section == "recommended actions" and (m := _ACTION_LINE.match(line)):
            actions.setdefault(m.group(1).lower(), m.group(2).strip())
        elif section == "voice of the customer" and line.startswith(">"):
            quotes.append(line.lstrip("> ").strip().strip('"'))
    note.summary = " ".join(summary).strip()
    for i, p in enumerate(note.pain_points):
        p.action = actions.get(p.theme.lower())
        # One quote per top theme, in the same order as the themes
        p.quote = quotes[i] if i < len(quotes) else None
    return note


def pulse_note(db: ReadOnlyDB, iso_week: str) -> Optional[PulseNote]:
    row = db.one(
        """SELECT a.content FROM artifacts a JOIN v_canonical_run cr ON cr.run_id = a.run_id
           WHERE cr.iso_week = ? AND a.artifact_type = 'markdown_note'""",
        [iso_week],
    )
    return parse_note(row["content"], iso_week) if row else None


def recommended_actions(db: ReadOnlyDB) -> List[dict]:
    """Every action the pulse has recommended, oldest week first."""
    rows = db.query(
        """SELECT cr.iso_week, a.content FROM artifacts a JOIN v_canonical_run cr ON cr.run_id = a.run_id
           WHERE a.artifact_type = 'markdown_note' ORDER BY cr.iso_week"""
    )
    out = []
    for r in rows:
        for p in parse_note(r["content"], r["iso_week"]).pain_points:
            if p.action:
                out.append({"iso_week": r["iso_week"], "theme": p.theme, "action": p.action})
    return out


def before_after(series: Dict[str, int], at_week: str, complete: set, n: int = 4) -> dict:
    """Average weekly complaints in the n complete weeks before `at_week` and the n
    complete weeks after it (the recommendation week itself belongs to neither).
    A theme with no history at all (renamed since) gets no numbers, not zeros."""
    if not series:
        return {"before": None, "after": None, "weeks_before": 0, "weeks_after": 0, "change": None}
    before = [series.get(w, 0) for w in sorted(w for w in complete if w < at_week)[-n:]]
    after = [series.get(w, 0) for w in sorted(w for w in complete if w > at_week)[:n]]
    avg = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    b, a = avg(before), avg(after)
    change = (a - b) / b if (a is not None and b) else None
    return {"before": b, "after": a, "weeks_before": len(before), "weeks_after": len(after), "change": change}
