"""The redesigned pages' data layer: week labels, note parsing, before/after."""
from dashboard.pulse_data import (
    WeekCoverage, before_after, parse_note, week_range_label, week_short, week_span,
)

NOTE = """# App Review Pulse — 2026-W50
Explore trends → [Open the dashboard](https://x/?week=2026-W50)

## Pulse Summary
Trading is the biggest problem.
Support follows.

## Top Themes
- **Trading Features**: 21 complaints (1–3★) of 33 reviews this week · about its usual ~16 a week
- **Customer Support**: 15 complaints (1–3★) of 20 reviews this week · **up 2.5× on its usual ~6 a week**
- **Charts**: 4 complaints (1–3★) of 9 reviews this week · no baseline yet

## Recommended Actions
1. **[Trading Features]** Fix the option chain refresh
2. **[Customer Support]** Add live chat
3. **[Charts]** Speed up chart loading

## Voice of the Customer
> "Orders fail at market open"
> "Nobody answers my ticket"
> "Charts take ages"

*Generated 13 Dec 2026, 11:22 UTC by the App Review Analyst Agent · run run_x*"""


def test_week_labels():
    assert week_range_label("2026-W50") == "7–13 Dec 2026"
    assert week_range_label("2026-W40") == "28 Sep – 4 Oct 2026"
    assert week_range_label("2026-W01") == "29 Dec 2025 – 4 Jan 2026"
    assert week_short("2026-W50") == "7 Dec"
    assert week_span("2026-W52", "2027-W02") == ["2026-W52", "2026-W53", "2027-W01", "2027-W02"]


def test_parse_note_reads_every_part():
    n = parse_note(NOTE, "2026-W50")
    assert n.summary == "Trading is the biggest problem. Support follows."
    assert [p.theme for p in n.pain_points] == ["Trading Features", "Customer Support", "Charts"]
    assert [p.status for p in n.pain_points] == ["normal", "spike", "no_baseline"]
    assert (n.pain_points[0].complaints, n.pain_points[0].reviews) == (21, 33)
    assert n.pain_points[1].action == "Add live chat"
    assert n.pain_points[2].quote == "Charts take ages"
    assert n.generated.startswith("Generated 13 Dec 2026")


def test_parse_old_style_note_still_works():
    old = "# T\n## Top Themes\n- **App Performance**\n## Recommended Actions\n1. **[App Performance]** Fix it\n"
    p = parse_note(old, "2026-W28").pain_points[0]
    assert (p.theme, p.status, p.action, p.complaints) == ("App Performance", "unknown", "Fix it", None)


def test_before_after_uses_complete_weeks_only():
    series = {"2026-W40": 10, "2026-W41": 10, "2026-W43": 4, "2026-W44": 6}
    complete = {"2026-W40", "2026-W41", "2026-W43", "2026-W44"}  # W42 had no collection
    ba = before_after(series, "2026-W42", complete)
    assert (ba["before"], ba["after"], ba["weeks_after"]) == (10, 5, 2)
    assert round(ba["change"], 2) == -0.5


def test_before_after_without_history_is_empty_not_zero():
    ba = before_after({}, "2026-W42", {"2026-W40", "2026-W44"})
    assert ba["before"] is None and ba["after"] is None


def test_coverage_needs_play_store():
    assert WeekCoverage("w", play=180, app_store=12).complete
    trickle = WeekCoverage("w", play=0, app_store=16)
    assert not trickle.complete and "App Store" in trickle.note
