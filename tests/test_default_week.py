"""The scheduled Monday run summarises the week that just ended."""
from datetime import datetime

from cli import last_complete_week


def test_monday_run_takes_the_week_that_just_ended():
    assert last_complete_week(datetime(2026, 12, 14, 6, 0)) == "2026-W50"   # Monday 06:00 UTC


def test_sunday_and_year_boundary():
    assert last_complete_week(datetime(2026, 12, 13, 23, 0)) == "2026-W49"  # W50 not over yet
    assert last_complete_week(datetime(2027, 1, 4, 6, 0)) == "2026-W53"     # 2026 has 53 ISO weeks
