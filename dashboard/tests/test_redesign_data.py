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


NEW_NOTE = """# App Review Pulse — 2026-W50
Explore trends → [Open the dashboard](https://x/?week=2026-W50)

## This week
**175 reviews · 3.3★ average · 43% complaints, 57% praise** (complaints 40% last week)
Steady overall mood, but trading complaints are the biggest pain.

## Top themes
- **User Experience** · 34 reviews: 4 complaints, 30 praise · complaints about their usual ~5 a week
> "The app makes investment details very easy to understand."
- **Trading Features** · 33 reviews: 21 complaints, 12 praise · biggest pain · complaints about their usual ~16 a week
> "After updating the app, the current market price is not moving."
- **Customer Support** · 20 reviews: 15 complaints, 5 praise · **complaints up 2.5× on their usual ~6 a week**
> "Support took a long time."

## Three action ideas
1. **[User Experience]** Keep the clean UI
2. **[Trading Features]** Fix the price feed
3. **[Customer Support]** Add live chat

## What users are saying
- **Praise:** Users like the clear investment details.
- **Questions and confusion:** Users ask how to turn off intraday.

*Generated 13 Dec 2026, 12:20 UTC by the App Review Analyst Agent · run r*"""


def test_parse_current_note_format():
    n = parse_note(NEW_NOTE, "2026-W50")
    assert n.summary == "Steady overall mood, but trading complaints are the biggest pain."
    ux, trd, sup = n.pain_points
    assert (ux.reviews, ux.complaints, ux.praise, ux.mostly_praise) == (34, 4, 30, True)
    assert trd.biggest_pain and not ux.biggest_pain and trd.status == "normal"
    assert sup.status == "spike" and sup.action == "Add live chat"
    assert trd.quote.startswith("After updating the app")
    assert n.users_praise.startswith("Users like") and n.users_ask.startswith("Users ask")


def test_tracked_problems_per_100_reviews_and_verdicts():
    from dashboard.pulse_data import tracked_problems
    weeks = [f"2026-W{n:02d}" for n in range(30, 42)]
    reviews = {w: 200 for w in weeks}
    reviews["2026-W40"] = 400  # a busy week: twice the reviews
    support = {w: 20 for w in weeks}
    support["2026-W40"] = 40   # complaints double, but so did all reviews: same rate
    trading = {w: (20 if w < "2026-W36" else 10) for w in weeks}
    actions = [
        {"iso_week": "2026-W33", "theme": "Support", "action": "Add chat", "flagged": True},
        {"iso_week": "2026-W41", "theme": "Support", "action": "Hire agents", "flagged": True},
        {"iso_week": "2026-W33", "theme": "Trading", "action": "Fix feed", "flagged": True},
        {"iso_week": "2026-W41", "theme": "Investing", "action": "Keep SIP UI", "flagged": False},
        {"iso_week": "2026-W40", "theme": "Charts", "action": "Speed up", "flagged": True},
    ]
    out = {t.theme: t for t in tracked_problems(
        actions, {"Support": support, "Trading": trading, "Charts": {w: 5 for w in weeks}},
        reviews, set(weeks), "2026-W41")}
    assert "Investing" not in out  # praise-led suggestion, not a problem
    assert out["Support"].verdict == "Unchanged" and out["Support"].needs_attention
    assert out["Support"].latest_action == "Hire agents" and len(out["Support"].flagged_weeks) == 2
    assert out["Trading"].verdict == "Improving" and round(out["Trading"].before) == 10 and round(out["Trading"].recent, 2) == 4.38
    assert out["Charts"].verdict == "Too early to tell"


PAIN_NOTE = NEW_NOTE.replace("""## Three action ideas
1. **[User Experience]** Keep the clean UI
2. **[Trading Features]** Fix the price feed
3. **[Customer Support]** Add live chat""", """## Top pain points and what to do
1. **Price stops refreshing after update** · Trading Features · 14 reviews → Fix the price feed
2. **Support never answers tickets** · Customer Support · 9 reviews → Add live chat
3. **[App Performance]** Profile chart loading""")


def test_parse_pain_point_lines():
    from dashboard.pulse_data import recommended_actions  # noqa: F401  (imported for API presence)
    n = parse_note(PAIN_NOTE, "2026-W50")
    assert [q["problem"] for q in n.problems] == ["Price stops refreshing after update", "Support never answers tickets"]
    assert n.problems[0] == {"problem": "Price stops refreshing after update", "theme": "Trading Features",
                             "reviews": 14, "action": "Fix the price feed"}


def test_complaint_level_and_note_usual():
    from dashboard.pulse_data import complaint_level
    assert complaint_level(0.43, 0.41, 175) == "usual"
    assert complaint_level(0.55, 0.41, 175) == "above"
    assert complaint_level(0.43, None, 175) == "unknown"
    n = parse_note(NEW_NOTE.replace("(complaints 40% last week)", "(usually 42%)").replace(
        "43% complaints", "43% complaints (usually 42%)"), "2026-W50")
    assert n.usual_complaint_share == 0.42


def test_versions_in_use():
    from dashboard.pulse_data import VersionReport, versions_in_use
    mk = lambda v, last: VersionReport(v, "2026-W40", 3, 50, 0.4, 0.4, 3.5, 3.5, "Same", last_week=last)  # noqa: E731
    reps = [mk("18.29.0", "2026-W50"), mk("18.28.1", "2026-W49"), mk("18.22.0", "2026-W44")]
    assert [r.version for r in versions_in_use(reps, ["2026-W47", "2026-W48", "2026-W49", "2026-W50"])] == \
        ["18.29.0", "18.28.1"]
    # Reviewed recently, but only by a few stragglers: no longer in use
    reps[1].latest_share = 0.0
    assert [r.version for r in versions_in_use(reps, ["2026-W47", "2026-W48", "2026-W49", "2026-W50"])] == \
        ["18.29.0"]
