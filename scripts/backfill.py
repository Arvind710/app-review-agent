"""Fill past weeks for the dashboard: analyse-only runs, oldest first, inside the daily Groq budget.

    uv run python scripts/backfill.py --from 2026-W23 --to 2026-W49 --redo-before 2026-12-14

Each week runs `cli.py run --week W --no-publish`: no Doc entry, no email draft.
Oldest first, because each week's baseline is built from the weeks before it.
Weeks that already have a completed run are skipped, so the script can run
daily until everything is filled. With --redo-before, a run that finished
before that date doesn't count: those weeks are re-run with the current pulse
logic (a re-run is a new run; the dashboard shows each week's newest one). It stops before the day's token budget runs
out and picks up the next day.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app_review_insights.config import load_config  # noqa: E402
from app_review_insights.llm.budget import limits_for  # noqa: E402
from app_review_insights.storage.db import Storage  # noqa: E402

# One week costs ~22K tokens; keep a margin so a week never dies half-way.
TOKENS_PER_WEEK_RESERVE = 30_000
# Enough Play Store pages to reach 12 weeks behind the oldest week (~22 pages
# reached back five months in testing).
PLAY_MAX_PAGES = "40"


def iso_weeks(start: str, end: str) -> list[str]:
    def monday(w: str) -> date:
        return date.fromisocalendar(int(w[:4]), int(w.split("W")[1]), 1)
    out, d = [], monday(start)
    while d <= monday(end):
        y, n, _ = d.isocalendar()
        out.append(f"{y}-W{n:02d}")
        d += timedelta(weeks=1)
    return out


def is_done(storage: Storage, week: str, redo_before: str | None = None) -> bool:
    sql = "SELECT 1 FROM runs WHERE iso_week = ? AND stage = 'done' AND status = 'completed'"
    params: list = [week]
    if redo_before:
        sql += " AND timestamp >= ?"
        params.append(redo_before)
    with storage._get_connection() as conn:
        row = conn.execute(sql + " LIMIT 1", params).fetchone()
    return row is not None


def tokens_used_today(storage: Storage) -> int:
    tokens, _ = storage.get_usage_since("day_bucket", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    return tokens


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", required=True)
    ap.add_argument("--to", dest="end", required=True)
    ap.add_argument("--max-weeks", type=int, default=10, help="Stop after this many weeks in one go")
    ap.add_argument("--redo-before", default=None,
                    help="YYYY-MM-DD: weeks whose only completed runs finished before this date are re-run")
    args = ap.parse_args()

    storage = Storage()
    day_budget = limits_for(load_config().llm_provider).budget_tpd
    todo = [w for w in iso_weeks(args.start, args.end) if not is_done(storage, w, args.redo_before)]
    print(f"Weeks still to fill: {len(todo)} {todo}")

    env = {**os.environ, "PLAY_MAX_PAGES": PLAY_MAX_PAGES,
           "DOCS_MCP_ENDPOINT": "", "GMAIL_MCP_ENDPOINT": ""}  # never publish from a backfill
    filled, failed = [], False
    for week in todo[: args.max_weeks]:
        used = tokens_used_today(storage)
        if used + TOKENS_PER_WEEK_RESERVE > day_budget:
            print(f"Stopping: {used:,} tokens used today; the next week could exceed the daily budget.")
            break
        print(f"--- {week} (tokens used today: {used:,})", flush=True)
        result = subprocess.run([sys.executable, "cli.py", "run", "--week", week, "--no-publish"], env=env)
        if result.returncode != 0:
            print(f"{week} failed; stopping so the next run retries it first.")
            failed = True
            break
        filled.append(week)

    remaining = [w for w in todo if w not in filled]
    print(f"Filled {len(filled)}: {filled}")
    print(f"Still to fill: {len(remaining)} {remaining}")
    # A budget stop is normal; only a failed week fails the job
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
