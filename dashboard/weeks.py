"""ISO-week helpers — the only place week strings are produced or shifted.

Format is zero-padded 'YYYY-Www' so lexicographic sort == chronological sort,
including across year boundaries and W53 years (edgecases §2.1–2.2).
Convention: ISO week of the UTC date portion of the timestamp (edgecases §2.5).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import List, Optional


def iso_week_of(value) -> Optional[str]:
    """'YYYY-Www' for a date / datetime / ISO-8601 string; None if unparseable."""
    if value is None:
        return None
    if isinstance(value, datetime):
        d = value.date()
    elif isinstance(value, date):
        d = value
    else:
        s = str(value).strip()
        if not s:
            return None
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        except ValueError:
            try:
                d = datetime.strptime(s[:10], "%Y-%m-%d").date()
            except ValueError:
                return None
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def week_to_monday(week: str) -> date:
    """Monday of an ISO week string."""
    year, w = week.split("-W")
    return date.fromisocalendar(int(year), int(w), 1)


def prior_weeks(week: str, n: int) -> List[str]:
    """The n ISO weeks strictly before `week`, most recent first.

    isocalendar-aware date math — never string decrement (edgecases §2.2).
    """
    monday = week_to_monday(week)
    return [iso_week_of(monday - timedelta(weeks=i)) for i in range(1, n + 1)]


def next_week(week: str) -> str:
    return iso_week_of(week_to_monday(week) + timedelta(weeks=1))


def weeks_between(start: str, end: str) -> int:
    """Whole ISO weeks from start to end (positive when end is later)."""
    return (week_to_monday(end) - week_to_monday(start)).days // 7

def get_available_weeks(db) -> List[str]:
    """Canonical weeks that actually have admitted reviews, descending.

    A run can exist for a week with no data (e.g. a publish-only run tagged
    with the upcoming week); those must not appear in the week picker.
    """
    rows = db.query(
        """
        SELECT cr.iso_week
        FROM v_canonical_run cr
        JOIN v_weekly_volume vv ON vv.iso_week = cr.iso_week
        WHERE vv.admitted_volume > 0
        ORDER BY cr.iso_week DESC
        """
    )
    return [row["iso_week"] for row in rows]

def get_latest_canonical_week(db) -> Optional[str]:
    """Return the most recent iso_week from canonical runs."""
    row = db.one("SELECT iso_week FROM v_canonical_run ORDER BY iso_week DESC LIMIT 1")
    return row["iso_week"] if row else None
