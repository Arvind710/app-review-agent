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
    """This week's themes (residual buckets excluded), most talked about first."""
    rows = db.query(
        f"""SELECT tw.label AS theme, COUNT(DISTINCT tw.review_id) AS reviews,
                   COUNT(DISTINCT CASE WHEN r.rating <= {COMPLAINT_MAX_RATING} THEN tw.review_id END) AS complaints,
                   COUNT(DISTINCT CASE WHEN r.rating > {COMPLAINT_MAX_RATING} THEN tw.review_id END) AS praise
            FROM v_theme_week tw JOIN reviews r ON r.review_id = tw.review_id
            WHERE tw.iso_week = ? GROUP BY tw.label""",
        [iso_week],
    )
    out = [dict(r) for r in rows if r["theme"] not in UNTHEMED_LABELS]
    out.sort(key=lambda r: (-r["reviews"], -r["complaints"], r["theme"]))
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


# Sentiment-only bucket: "great app" / "worst app" names no part of the product, so
# the pulse never ranks it as a top theme (summarize/generate.py, non_actionable_themes).
NON_TOPIC_LABELS = {"Overall Satisfaction"}


def theme_palette(db: ReadOnlyDB) -> Dict[str, str]:
    """One colour per theme for the whole dashboard, so a theme is the same colour
    on every chart and every filter. Only the themes the current pulses use get a
    colour (names left over from old runs would push two themes onto one colour);
    anything else is grey."""
    from collections import defaultdict
    from dashboard.ui import theme_colors
    labels = [r["label"] for r in db.query("SELECT DISTINCT label FROM v_theme_week")]
    colors = theme_colors([x for x in labels if x not in UNTHEMED_LABELS | NON_TOPIC_LABELS])
    return defaultdict(lambda: "#A5A39E", colors)


def top_themes_by_week(db: ReadOnlyDB, weeks: List[str], k: int = 3) -> Dict[str, List[dict]]:
    """For each week, the k themes users talked about most (by reviews), the same
    rule the pulse uses before its pain/spike promotions."""
    rows = [r for r in theme_complaints_by_week(db) if r["iso_week"] in set(weeks)
            and r["theme"] not in NON_TOPIC_LABELS]
    out: Dict[str, List[dict]] = {w: [] for w in weeks}
    for r in rows:
        out[r["iso_week"]].append(r)
    for w in out:
        out[w] = sorted(out[w], key=lambda r: (-r["reviews"], -r["complaints"], r["theme"]))[:k]
    return out


# --- app versions --------------------------------------------------------------

@dataclass
class VersionReport:
    version: str
    first_week: str
    weeks: int
    reviews: int
    complaint_share: float
    others_complaint_share: Optional[float]   # other versions' reviews in the same weeks
    avg_rating: Optional[float]
    others_avg_rating: Optional[float]
    verdict: str                              # "Worse" | "Better" | "Same" | "Too few reviews"
    stands_out: Optional[str] = None          # theme over-represented in its complaints
    stands_out_ratio: Optional[float] = None
    peak_share: Optional[float] = None        # largest share of a week's reviews it reached (uptake)
    last_week: str = ""                       # latest week it was reviewed in
    latest_share: Optional[float] = None      # its share of reviews in the latest counted week

    @property
    def gap_pts(self) -> Optional[float]:
        if self.others_complaint_share is None:
            return None
        return 100 * (self.complaint_share - self.others_complaint_share)


def _verdict(p1: float, n1: int, p2: Optional[float], n2: int, min_n: int) -> str:
    """Worse/Better only when the gap in complaint share is beyond ~2 standard errors."""
    if n1 < min_n or p2 is None or n2 < min_n:
        return "Too few reviews"
    pooled = (p1 * n1 + p2 * n2) / (n1 + n2)
    se = (pooled * (1 - pooled) * (1 / n1 + 1 / n2)) ** 0.5
    if se and abs(p1 - p2) > 2 * se:
        return "Worse" if p1 > p2 else "Better"
    return "Same"


def _version_key(v: str):
    return [int(x) if x.isdigit() else 0 for x in v.split(".")]


def version_reports(db: ReadOnlyDB, up_to_week: str, min_reviews: int = 30, limit: int = 8,
                    weeks: Optional[set] = None) -> List[VersionReport]:
    """Each recent app version against the other versions reviewed in the same weeks.

    Comparing within the same weeks keeps a busy news week or a market crash from
    being blamed on whichever version happened to be current. `weeks` limits the
    comparison to weeks with complete collection: in an App-Store-only week a
    handful of reviews would decide the verdict."""
    rows = db.query(
        f"""SELECT app_version AS v, iso_week AS w, COUNT(*) AS n,
                   SUM(rating <= {COMPLAINT_MAX_RATING}) AS c, SUM(rating) AS rs, COUNT(rating) AS rn
            FROM reviews WHERE app_version IS NOT NULL AND app_version != '' AND iso_week <= ?
              AND source IN ('app_store_in', 'play_store_in')
            GROUP BY app_version, iso_week""",
        [up_to_week],
    )
    by_v: Dict[str, Dict[str, dict]] = {}
    week_tot: Dict[str, dict] = {}
    for r in rows:
        if weeks is not None and r["w"] not in weeks:
            continue
        by_v.setdefault(r["v"], {})[r["w"]] = dict(r)
        t = week_tot.setdefault(r["w"], {"n": 0, "c": 0, "rs": 0, "rn": 0})
        for k in t:
            t[k] += r[k] or 0
    versions = sorted((v for v, ws in by_v.items() if sum(x["n"] for x in ws.values()) >= min_reviews),
                      key=_version_key, reverse=True)[:limit]
    out = []
    for v in versions:
        ws = by_v[v]
        n = sum(x["n"] for x in ws.values())
        c = sum(x["c"] or 0 for x in ws.values())
        rs, rn = sum(x["rs"] or 0 for x in ws.values()), sum(x["rn"] for x in ws.values())
        on = sum(week_tot[w]["n"] - ws[w]["n"] for w in ws)
        oc = sum(week_tot[w]["c"] - (ws[w]["c"] or 0) for w in ws)
        ors = sum(week_tot[w]["rs"] - (ws[w]["rs"] or 0) for w in ws)
        orn = sum(week_tot[w]["rn"] - ws[w]["rn"] for w in ws)
        share, oshare = c / n, (oc / on if on else None)
        rep = VersionReport(
            version=v, first_week=min(ws), weeks=len(ws), reviews=n,
            complaint_share=share, others_complaint_share=oshare,
            avg_rating=rs / rn if rn else None, others_avg_rating=ors / orn if orn else None,
            verdict=_verdict(share, n, oshare, on, min_reviews),
        )
        rep.stands_out, rep.stands_out_ratio = _standout_theme(db, v, sorted(ws))
        rep.peak_share = max((ws[w]["n"] / week_tot[w]["n"] for w in ws if week_tot[w]["n"]), default=None)
        rep.last_week = max(ws)
        latest = max(week_tot) if week_tot else None
        rep.latest_share = (ws[latest]["n"] / week_tot[latest]["n"]
                            if latest in ws and week_tot[latest]["n"] else 0.0)
        out.append(rep)
    return out


IN_USE_MIN_SHARE = 0.03  # below this share of the latest week's reviews, a version is a straggler


def versions_in_use(reports: List[VersionReport], recent_weeks: List[str]) -> List[VersionReport]:
    """Versions people still use (newest first): reviewed in the recent weeks and at
    least 3% of the latest week's reviews, so a few stragglers on an old release
    don't make it this week's news."""
    recent = set(recent_weeks)
    return [r for r in reports if r.last_week in recent
            and (r.latest_share is None or r.latest_share >= IN_USE_MIN_SHARE)]


def _standout_theme(db: ReadOnlyDB, version: str, weeks: List[str], min_complaints: int = 5):
    """The theme whose share of this version's complaints is highest relative to its
    share of other versions' complaints in the same weeks (at least 1.5x)."""
    if not weeks:
        return None, None
    q = ",".join("?" * len(weeks))
    rows = db.query(
        f"""SELECT tw.label AS theme, SUM(r.app_version = ?) AS mine, SUM(r.app_version != ?) AS other
            FROM v_theme_week tw JOIN reviews r ON r.review_id = tw.review_id
            WHERE r.rating <= {COMPLAINT_MAX_RATING} AND tw.iso_week IN ({q}) AND r.app_version IS NOT NULL
            GROUP BY tw.label""",
        [version, version, *weeks],
    )
    rows = [r for r in rows if r["theme"] not in UNTHEMED_LABELS | NON_TOPIC_LABELS]
    mine_tot, other_tot = sum(r["mine"] or 0 for r in rows), sum(r["other"] or 0 for r in rows)
    if not mine_tot or other_tot < 30:  # too little to compare against
        return None, None
    best, k = None, len(rows)
    for r in rows:
        if (r["mine"] or 0) < min_complaints:
            continue
        # +1 smoothing: a theme other versions barely mention can't produce a huge ratio
        ratio = ((r["mine"] + 1) / (mine_tot + k)) / (((r["other"] or 0) + 1) / (other_tot + k))
        if ratio >= 1.5 and (best is None or ratio > best[1]):
            best = (r["theme"], ratio)
    return best if best else (None, None)


def version_weekly(db: ReadOnlyDB, version: str, up_to_week: str, min_n: int = 5) -> List[dict]:
    """Complaint share per week: this version against all other versions. Weeks
    where either side has fewer than `min_n` reviews are left out (too noisy)."""
    rows = db.query(
        f"""SELECT iso_week AS w, SUM(app_version = ?) AS n, SUM(app_version = ? AND rating <= {COMPLAINT_MAX_RATING}) AS c,
                   SUM(app_version != ?) AS on_, SUM(app_version != ? AND rating <= {COMPLAINT_MAX_RATING}) AS oc
            FROM reviews WHERE app_version IS NOT NULL AND app_version != '' AND iso_week <= ?
              AND source IN ('app_store_in', 'play_store_in')
            GROUP BY iso_week HAVING n >= ? AND on_ >= ? ORDER BY iso_week""",
        [version, version, version, version, up_to_week, min_n, min_n],
    )
    return [{"iso_week": r["w"], "reviews": r["n"], "share": r["c"] / r["n"],
             "others_share": (r["oc"] / r["on_"]) if r["on_"] else None} for r in rows]


# --- the stored pulse note ---------------------------------------------------

@dataclass
class PainPoint:
    """One of the pulse's top 3 themes (named for its first, pain-first version)."""
    theme: str
    detail: str = ""          # "34 reviews: 4 complaints, 30 praise · complaints about their usual ~5 a week"
    complaints: Optional[int] = None
    reviews: Optional[int] = None
    status: str = "unknown"   # spike | normal | below | no_baseline | unknown (older notes)
    action: Optional[str] = None
    quote: Optional[str] = None
    praise: Optional[int] = None   # None on notes from before the mood split
    biggest_pain: bool = False

    @property
    def mostly_praise(self) -> bool:
        return self.praise is not None and self.complaints is not None and self.praise > self.complaints


@dataclass
class PulseNote:
    iso_week: str
    summary: str = ""          # the headline sentence (older notes: the summary paragraph)
    pain_points: List[PainPoint] = field(default_factory=list)
    generated: Optional[str] = None
    low_signal: bool = False
    users_praise: str = ""
    users_ask: str = ""
    problems: List[dict] = field(default_factory=list)   # pain points: problem, theme, reviews, action
    usual_complaint_share: Optional[float] = None        # the pulse's own "usually X%"


_PAIN_LINE = re.compile(r"^\d+\.\s+\*\*(.+?)\*\*\s+·\s+(.+?)\s+·\s+(\d+) reviews?\s+→\s+(.*)$")
_THEME_LINE = re.compile(r"^- \*\*(.+?)\*\*(?:\s*[:·]\s*(.*))?$")
_ACTION_LINE = re.compile(r"^\d+\.\s+\*\*\[(.+?)\]\*\*\s*(.*)$")
_COUNTS_OLD = re.compile(r"(\d+) complaints \(1–3★\) of (\d+) reviews")
_COUNTS = re.compile(r"(\d+) reviews: (\d+) complaints, (\d+) praise")
_VOICE = re.compile(r"^- \*\*(Praise|Questions and confusion):\*\*\s*(.*)$")


def _status(detail: str) -> str:
    d = detail.lower()
    if ("up " in d and "×" in d) or "new this week" in d:
        return "spike"
    if "below its usual" in d or "below their usual" in d:
        return "below"
    if "about its usual" in d or "about their usual" in d:
        return "normal"
    if "no baseline" in d:
        return "no_baseline"
    return "unknown"


def _theme(m: "re.Match") -> PainPoint:
    detail = (m.group(2) or "").replace("**", "")
    p = PainPoint(theme=m.group(1), detail=detail, status=_status(detail),
                  biggest_pain=("biggest pain" in detail or "most complaints" in detail))
    if c := _COUNTS.search(detail):
        p.reviews, p.complaints, p.praise = int(c.group(1)), int(c.group(2)), int(c.group(3))
    elif c := _COUNTS_OLD.search(detail):
        p.complaints, p.reviews = int(c.group(1)), int(c.group(2))
    return p


def parse_note(markdown: str, iso_week: str) -> PulseNote:
    """Read the pulse note the pipeline rendered (summarize/render.py) back into parts.
    Reads both the current format and the older pain-first one."""
    note = PulseNote(iso_week=iso_week)
    section, summary, loose_quotes, actions = None, [], [], {}
    inline_quotes = False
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
        if section == "this week":
            if not line.startswith("**"):  # the bold line is the mood numbers, shown as cards
                summary.append(line)
            elif m := re.search(r"\(usually (\d+)%\)", line):
                note.usual_complaint_share = int(m.group(1)) / 100
        elif section == "pulse summary":
            summary.append(line)
        elif section == "top themes":
            if m := _THEME_LINE.match(line):
                note.pain_points.append(_theme(m))
            elif line.startswith(">") and note.pain_points:
                note.pain_points[-1].quote = line.lstrip("> ").strip().strip('"')
                inline_quotes = True
        elif section in ("recommended actions", "three action ideas", "top pain points and what to do") \
                and (m := _ACTION_LINE.match(line)):
            actions.setdefault(m.group(1).lower(), m.group(2).strip())
        elif section == "top pain points and what to do" and (m := _PAIN_LINE.match(line)):
            note.problems.append({"problem": m.group(1), "theme": m.group(2), "reviews": int(m.group(3)),
                                  "action": m.group(4).strip()})
        elif section in ("voice of the customer", "in their words") and line.startswith(">"):
            loose_quotes.append(line.lstrip("> ").strip().strip('"'))
        elif section == "what users are saying" and (m := _VOICE.match(line)):
            if m.group(1) == "Praise":
                note.users_praise = m.group(2).strip()
            else:
                note.users_ask = m.group(2).strip()
    note.summary = " ".join(summary).strip()
    for i, p in enumerate(note.pain_points):
        p.action = actions.get(p.theme.lower())
        if not inline_quotes:  # older notes: one quote per theme, in theme order
            p.quote = loose_quotes[i] if i < len(loose_quotes) else None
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
        note = parse_note(r["content"], r["iso_week"])
        # Newer notes tie each action to a pain point: always a problem
        for q in note.problems:
            out.append({"iso_week": r["iso_week"], "theme": q["theme"], "action": q["action"],
                        "flagged": True, "problem": q["problem"]})
        for p in note.pain_points:
            if p.action:
                out.append({"iso_week": r["iso_week"], "theme": p.theme, "action": p.action,
                            "flagged": is_flagged(p), "problem": None})
    return out


def pain_points(db: ReadOnlyDB, iso_week: str) -> List[dict]:
    """The week's pain points with the review IDs behind each count (pipeline
    artifact 'pain_points'); [] for weeks from before pain points existed."""
    import json
    row = db.one(
        """SELECT a.content FROM artifacts a JOIN v_canonical_run cr ON cr.run_id = a.run_id
           WHERE cr.iso_week = ? AND a.artifact_type = 'pain_points'""",
        [iso_week],
    )
    try:
        return json.loads(row["content"]) if row else []
    except (TypeError, ValueError):
        return []


def complaint_level(share: float, usual: Optional[float], n: int) -> str:
    """'usual' | 'above' | 'below' | 'unknown': the pulse's rule. Above or below
    only when the gap from the usual share is more than chance would explain at
    this many reviews (about 2 standard errors)."""
    if usual is None or not n:
        return "unknown"
    se = (usual * (1 - usual) / n) ** 0.5
    if abs(share - usual) <= 2 * se:
        return "usual"
    return "above" if share > usual else "below"


def usual_complaint_share(db: ReadOnlyDB, iso_week: str, n: int = 12) -> Optional[float]:
    """Complaints as a share of all reviews over the n complete weeks before iso_week
    (the same 'usual' the pulse uses); None with fewer than 4 such weeks."""
    weeks = [r for r in weekly_overview(db) if r["complete"] and r["iso_week"] < iso_week][-n:]
    if len(weeks) < 4:
        return None
    total = sum(r["reviews"] for r in weeks)
    return sum(r["complaints"] for r in weeks) / total if total else None


def is_flagged(p: PainPoint) -> bool:
    """A top theme counts as a flagged problem when the pulse treated it as one:
    the biggest pain, a spike, or more complaints than praise. Older pain-first
    notes ranked only problems, so all their themes count."""
    if p.praise is None:
        return True
    return p.biggest_pain or p.status == "spike" or (p.complaints or 0) >= p.praise


@dataclass
class TrackedProblem:
    theme: str
    flagged_weeks: List[str]
    weeks_seen: int                  # comparable weeks since the first flag
    before: Optional[float]          # complaints per 100 reviews, 4 comparable weeks up to the first flag
    recent: Optional[float]          # complaints per 100 reviews, the last 4 comparable weeks
    verdict: str                     # Improving | Unchanged | Getting worse | Too early to tell
    latest_action: Optional[str]
    still_flagged: bool              # flagged in the latest pulse
    per_week: Dict[str, float] = field(default_factory=dict)

    @property
    def needs_attention(self) -> bool:
        return self.still_flagged and self.verdict in ("Getting worse", "Unchanged")


VERDICT_ORDER = {"Getting worse": 0, "Unchanged": 1, "Too early to tell": 2, "Improving": 3}


def tracked_problems(actions: List[dict], theme_week_complaints: Dict[str, Dict[str, int]],
                     week_reviews: Dict[str, int], complete: set, up_to_week: str,
                     n: int = 4, threshold: float = 0.2) -> List[TrackedProblem]:
    """One entry per theme the pulse has flagged as a problem, oldest flag first.

    Complaints are counted per 100 reviews of the whole week, so a busy week (a
    market event, a store feature) doesn't read as a worsening theme. The verdict
    compares the n comparable weeks up to the first flag with the last n."""
    acts = [a for a in actions if a["iso_week"] <= up_to_week]
    latest_week = max((a["iso_week"] for a in acts), default=None)
    comparable = sorted(w for w in complete if w <= up_to_week and week_reviews.get(w))
    by_theme: Dict[str, List[dict]] = {}
    for a in acts:
        if a.get("flagged", True):
            by_theme.setdefault(a["theme"], []).append(a)
    out = []
    for theme, flags in by_theme.items():
        series = theme_week_complaints.get(theme, {})
        rate = {w: 100 * series.get(w, 0) / week_reviews[w] for w in comparable}
        first = min(f["iso_week"] for f in flags)
        before_w = [w for w in comparable if w <= first][-n:]
        recent_w = comparable[-n:]
        avg = lambda ws: sum(rate[w] for w in ws) / len(ws) if ws else None  # noqa: E731
        before, recent = avg(before_w), avg(recent_w)
        after_first = [w for w in comparable if w > first]
        if not series:
            verdict = "Too early to tell"  # theme renamed since; no history under this name
        elif len(after_first) < n or not before_w or set(before_w) & set(recent_w):
            verdict = "Too early to tell"
        elif before and (recent - before) / before <= -threshold:
            verdict = "Improving"
        elif before and (recent - before) / before >= threshold:
            verdict = "Getting worse"
        else:
            verdict = "Unchanged"
        out.append(TrackedProblem(
            theme=theme, flagged_weeks=sorted({f["iso_week"] for f in flags}),
            weeks_seen=len([w for w in comparable if w >= first]),
            before=before, recent=recent, verdict=verdict,
            latest_action=max(flags, key=lambda f: f["iso_week"])["action"],
            still_flagged=any(f["iso_week"] == latest_week for f in flags),
            per_week=rate,
        ))
    out.sort(key=lambda t: (not t.needs_attention, VERDICT_ORDER[t.verdict], -len(t.flagged_weeks), t.theme))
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


# --- data for the tested patterns and the version drill-down ------------------

def insight_frames(db: ReadOnlyDB, weeks: List[str]):
    """Reviews and their theme labels in the given weeks, as DataFrames for
    dashboard.insights."""
    import pandas as pd
    if not weeks:
        return pd.DataFrame(columns=["review_id", "iso_week", "rating", "review_date"]), \
            pd.DataFrame(columns=["review_id", "label"])
    q = ",".join("?" * len(weeks))
    reviews = pd.DataFrame(db.query(
        f"""SELECT review_id, iso_week, rating, review_date FROM reviews
            WHERE iso_week IN ({q}) AND source IN ('app_store_in', 'play_store_in')""", list(weeks)),
        columns=["review_id", "iso_week", "rating", "review_date"])
    themes = pd.DataFrame(db.query(
        f"SELECT review_id, label FROM v_theme_week WHERE iso_week IN ({q})", list(weeks)),
        columns=["review_id", "label"])
    return reviews, themes


@dataclass
class VersionComparison:
    other: str                 # the version compared against (or "other versions")
    weeks: int
    n: int
    complaint_share: float
    other_n: int
    other_complaint_share: float
    avg_rating: Optional[float]
    other_avg_rating: Optional[float]
    verdict: str               # "Worse" | "Better" | "Same" | "Too few reviews"


def _stats_for(db: ReadOnlyDB, version_clause: str, params: list, weeks: List[str]):
    q = ",".join("?" * len(weeks))
    row = db.one(
        f"""SELECT COUNT(*) AS n, SUM(rating <= {COMPLAINT_MAX_RATING}) AS c, AVG(rating) AS r
            FROM reviews WHERE {version_clause} AND iso_week IN ({q})
              AND source IN ('app_store_in', 'play_store_in')""", [*params, *weeks])
    return (row["n"] or 0), (row["c"] or 0), row["r"]


def compare_with_previous(db: ReadOnlyDB, version: str, reports: List["VersionReport"],
                          weeks: set, min_reviews: int = 30) -> Optional[VersionComparison]:
    """This version against the one released before it, counted only in the weeks
    both were being reviewed: the release question ("did the update help?")
    without blaming a market week on either."""
    older = sorted((r.version for r in reports if _version_key(r.version) < _version_key(version)),
                   key=_version_key, reverse=True)
    if not older:
        return None
    prev = older[0]
    q_w = ",".join("?" * len(weeks)) if weeks else "''"
    both = db.query(
        f"""SELECT iso_week FROM reviews WHERE app_version IN (?, ?) AND iso_week IN ({q_w})
            GROUP BY iso_week HAVING SUM(app_version = ?) >= 1 AND SUM(app_version = ?) >= 1""",
        [version, prev, *sorted(weeks), version, prev])
    overlap = [r["iso_week"] for r in both]
    if not overlap:
        return VersionComparison(prev, 0, 0, 0.0, 0, 0.0, None, None, "Too few reviews")
    n, c, r = _stats_for(db, "app_version = ?", [version], overlap)
    pn, pc, pr = _stats_for(db, "app_version = ?", [prev], overlap)
    share, pshare = (c / n if n else 0.0), (pc / pn if pn else 0.0)
    return VersionComparison(prev, len(overlap), n, share, pn, pshare, r, pr,
                             _verdict(share, n, pshare if pn else None, pn, min_reviews))


def version_theme_mix(db: ReadOnlyDB, version: str, weeks: List[str], top: int = 5) -> List[dict]:
    """What this version's complaints are about, against other versions' complaints
    in the same weeks (shares of each side's complaints)."""
    if not weeks:
        return []
    q = ",".join("?" * len(weeks))
    rows = db.query(
        f"""SELECT tw.label AS theme, SUM(r.app_version = ?) AS mine, SUM(r.app_version != ?) AS other
            FROM v_theme_week tw JOIN reviews r ON r.review_id = tw.review_id
            WHERE r.rating <= {COMPLAINT_MAX_RATING} AND tw.iso_week IN ({q}) AND r.app_version IS NOT NULL
            GROUP BY tw.label""",
        [version, version, *weeks])
    rows = [r for r in rows if r["theme"] not in UNTHEMED_LABELS | NON_TOPIC_LABELS]
    mine_tot, other_tot = sum(r["mine"] or 0 for r in rows), sum(r["other"] or 0 for r in rows)
    if not mine_tot:
        return []
    out = [{"theme": r["theme"], "mine": (r["mine"] or 0) / mine_tot,
            "others": (r["other"] or 0) / other_tot if other_tot else None, "count": r["mine"] or 0}
           for r in rows]
    return sorted(out, key=lambda x: x["mine"], reverse=True)[:top]


def version_weeks(db: ReadOnlyDB, version: str, weeks: set) -> List[str]:
    q = ",".join("?" * len(weeks)) if weeks else "''"
    return [r["iso_week"] for r in db.query(
        f"SELECT DISTINCT iso_week FROM reviews WHERE app_version = ? AND iso_week IN ({q}) ORDER BY iso_week",
        [version, *sorted(weeks)])]
