"""Pain-first pulse: themes ranked by complaints, quotes short and readable."""
import pytest

from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ReviewRecord, ThemeRecord
from app_review_insights.summarize.select import (
    rank_by_pain, select_quotes, validate_quote_substring,
)


def _review(rid, text, rating):
    return ReviewRecord(review_id=rid, source="test", original_id=rid, title=None, text=text,
                        rating=rating, review_date="2026-12-01", app_version="1",
                        storefront="in", locale="en")


@pytest.fixture
def storage(tmp_path):
    db = Storage(str(tmp_path / "t.db"))
    rows = [
        # Praise-heavy theme: large but few complaints
        *[_review(f"ux{i}", "Very clean and simple interface, easy to use for beginners and experts alike.", 5) for i in range(8)],
        _review("ux_bad", "The new layout hides my holdings two taps deep and I cannot find the sell button quickly.", 2),
        # Smaller theme, mostly complaints
        *[_review(f"perf{i}", "App freezes on the order screen every morning at market open, so my orders go in late.", 1) for i in range(4)],
        _review("perf_long", "Dear team, " + "this keeps crashing. " * 60, 1),
        _review("perf_red", "[REDACTED_NAME] here, the app crashed during my intraday trade and I lost money on it.", 1),
        # Sentiment-only bucket
        *[_review(f"sat{i}", "Worst app ever, totally useless and a waste of time for everyone.", 1) for i in range(9)],
    ]
    for r in rows:
        db.upsert_review(r)
    return db


@pytest.fixture
def themes():
    ux = [f"ux{i}" for i in range(8)] + ["ux_bad"]
    perf = [f"perf{i}" for i in range(4)] + ["perf_long", "perf_red"]
    sat = [f"sat{i}" for i in range(9)]
    return [
        ThemeRecord("t1", "run", "User Experience", len(ux), ux),
        ThemeRecord("t2", "run", "App Performance", len(perf), perf),
        ThemeRecord("t3", "run", "Overall Satisfaction", len(sat), sat),
        ThemeRecord("t4", "run", "Unthemed", 50, []),
    ]


def test_complaints_outrank_volume(themes, storage):
    ranked = rank_by_pain(themes, storage, exclude=["Overall Satisfaction"])
    labels = [t.label for t, _ in ranked]
    assert labels == ["App Performance", "User Experience"]
    perf_stats = ranked[0][1]
    assert (perf_stats.total, perf_stats.complaints) == (6, 6)


def test_sentiment_and_residual_buckets_never_ranked(themes, storage):
    labels = [t.label for t, _ in rank_by_pain(themes, storage, exclude=["Overall Satisfaction"])]
    assert "Overall Satisfaction" not in labels and "Unthemed" not in labels


def test_quotes_prefer_short_complaints_without_redactions(themes, storage):
    ranked = [t for t, _ in rank_by_pain(themes, storage, exclude=["Overall Satisfaction"])]
    quotes = select_quotes(ranked, storage)
    assert quotes[0].startswith("App freezes on the order screen")
    # User Experience is mostly praise (8 of 9), so its quote is praise
    assert quotes[1].startswith("Very clean and simple interface")
    assert all("[REDACTED" not in q for q in quotes)


def test_quotes_stay_verbatim(themes, storage):
    ranked = [t for t, _ in rank_by_pain(themes, storage, exclude=["Overall Satisfaction"])]
    sources = [r.text for r in storage.get_reviews_by_ids([rid for t in ranked for rid in t.member_review_ids])]
    for q in select_quotes(ranked, storage, max_length=60):
        assert validate_quote_substring(q, sources)


# --- quote quality -----------------------------------------------------------
from app_review_insights.summarize.select import _is_quotable, _quote_score  # noqa: E402


def test_shouting_is_not_quotable():
    assert not _is_quotable("TOTALLY FRAUD APP THEY TOOK ALL MY MONEY DO NOT USE IT EVER")


def test_repeated_words_are_not_quotable():
    assert not _is_quotable("Totally fraud fraud fraud and only fraud, avoid this application")


def test_hinglish_is_not_quotable():
    assert not _is_quotable("Pichle 2 saal me yeh application mere lagbhag 20 lakh rupaye kha gayi hai")


def test_plain_english_complaint_is_quotable():
    assert _is_quotable("Earlier the app showed all listed companies and their share performance, but it's gone now.")
    # A stray Hindi-looking word does not disqualify an English review
    assert _is_quotable("The charts take forever to load and the app me crashes when I open options.")


def test_quotable_review_beats_shorter_unquotable_one():
    good = "Orders sit pending for minutes during market open and then fail without any reason given to me."
    bad = "FRAUD FRAUD FRAUD APP"
    assert _quote_score(good) < _quote_score(bad)


# --- hybrid window: this week's counts against the theme's usual week ---------
from app_review_insights.summarize.select import scope_to_week  # noqa: E402

WEEKS = ["2026-W40", "2026-W41", "2026-W42", "2026-W43", "2026-W44"]


def _wk(rid, week, rating, source="play_store_in"):
    r = _review(rid, f"review {rid} about the app being slow on the order screen today", rating)
    r.iso_week, r.source = week, source
    return r


@pytest.fixture
def weekly(tmp_path):
    """Support: 3 complaints a week, then 12 in W44 (a spike).
    Trading: steady 15 a week (bigger, but normal). Charts: 2 a week.
    Each week also has 40 praise reviews, so all weeks have >= 50 Play Store reviews."""
    db = Storage(str(tmp_path / "w.db"))
    sup, trd, cht = [], [], []
    for w in WEEKS:
        n_sup = 12 if w == "2026-W44" else 3
        sup += [_wk(f"s{w}{i}", w, 1) for i in range(n_sup)]
        trd += [_wk(f"t{w}{i}", w, 2) for i in range(15)]
        cht += [_wk(f"c{w}{i}", w, 2) for i in range(2)]
    praise = [_wk(f"p{w}{i}", w, 5) for w in WEEKS for i in range(40)]
    for r in sup + trd + cht + praise:
        db.upsert_review(r)

    def th(tid, label, revs):
        return ThemeRecord(tid, "run", label, len(revs), [r.review_id for r in revs])
    return db, [th("sup", "Customer Support", sup), th("trd", "Trading", trd), th("cht", "Charts", cht),
                th("res", "Unthemed", praise)]


def test_counts_are_this_week_only_with_a_baseline(weekly):
    db, themes = weekly
    ranked = dict((t.label, s) for t, s in rank_by_pain(themes, db, iso_week="2026-W44"))
    assert (ranked["Trading"].complaints, ranked["Trading"].total) == (15, 15)
    assert ranked["Trading"].baseline == 15 and not ranked["Trading"].is_spike
    assert ranked["Customer Support"].baseline == 3 and ranked["Customer Support"].is_spike


def test_no_baseline_before_four_earlier_weeks(weekly):
    db, themes = weekly
    s = dict((t.label, s) for t, s in rank_by_pain(themes, db, iso_week="2026-W43"))["Trading"]
    assert s.baseline_weeks == 3 and not s.has_baseline and s.ratio is None and not s.is_spike


def test_gap_weeks_do_not_drag_the_baseline_down(weekly):
    db, themes = weekly
    # W45 has no reviews at all; W46's baseline still averages only weeks with data
    extra = [_wk(f"t46{i}", "2026-W46", 2) for i in range(15)]
    # W45: only an App Store trickle, so it must not count as a baseline week either
    extra += [_wk(f"a45{i}", "2026-W45", 1, source="app_store_in") for i in range(10)]
    for r in extra:
        db.upsert_review(r)
    themes[1].member_review_ids += [r.review_id for r in extra]  # W45 trickle lands in Trading too
    s = dict((t.label, s) for t, s in rank_by_pain(themes, db, iso_week="2026-W46"))["Trading"]
    assert s.baseline_weeks == 5 and s.baseline == 15


def test_a_spike_outside_the_top_k_takes_a_slot(weekly):
    db, themes = weekly
    top = [t.label for t, _ in rank_by_pain(themes, db, iso_week="2026-W44", k=1)]
    assert top == ["Customer Support"]  # Trading has more complaints, but it's a normal week


def test_scope_to_week_keeps_only_that_weeks_members(weekly):
    db, themes = weekly
    scoped = scope_to_week(themes[0], db, "2026-W44")
    assert scoped.member_count == 12 and all(i.startswith("s2026-W44") for i in scoped.member_review_ids)


def test_render_says_how_the_week_compares():
    from app_review_insights.summarize.render import _vs_usual
    assert "up 4.0×" in _vs_usual({"complaints": 12, "baseline": 3.0, "spike": True})
    assert "about their usual ~15" in _vs_usual({"complaints": 15, "baseline": 15.0, "spike": False})
    assert _vs_usual({"complaints": 5, "baseline": None, "spike": False}) == " · no baseline yet"
    assert _vs_usual({"complaints": 5, "total": 9}) == ""  # notes made before baselines existed


def test_unsupported_rise_is_detected():
    from app_review_insights.summarize.generate import claims_unsupported_rise
    calm = {"A": {"spike": False}, "B": {"spike": False}}
    assert claims_unsupported_rise("Trading complaints surged this week.", calm)
    assert not claims_unsupported_rise("Trading complaints stayed near their usual level.", calm)
    assert not claims_unsupported_rise("Support complaints spiked.", {"A": {"spike": True}})


def test_clear_quote_beats_text_speak_with_numbers():
    unclear = "Can u solve this part On option trading 0.25 on the target behind gap hit and also 0.25 sl hit after sl. set point"
    clear = "The app takes so long to load the strike price chart that I miss my entry every single morning."
    assert _quote_score(clear) < _quote_score(unclear)


# --- most talked about, with mood -------------------------------------------
from app_review_insights.summarize.select import (  # noqa: E402
    rank_by_volume, biggest_pain, week_mood, voice_snippets,
)


def test_volume_ranks_what_users_talk_about_most(themes, storage):
    ranked = rank_by_volume(themes, storage, exclude=["Overall Satisfaction"])
    assert [t.label for t, _ in ranked] == ["User Experience", "App Performance"]
    ux = ranked[0][1]
    assert (ux.total, ux.complaints, ux.praise) == (9, 1, 8)
    assert biggest_pain(ranked) == "App Performance"


def test_volume_keeps_the_biggest_pain_in_the_top(themes, storage):
    top = [t.label for t, _ in rank_by_volume(themes, storage, exclude=["Overall Satisfaction"], k=1)]
    assert top == ["App Performance"]  # 9 reviews of mostly praise lose the only slot to the pain


def test_volume_keeps_a_spike(weekly):
    db, themes = weekly
    # Add a big, calm theme that outranks Support on volume
    calm = [_wk(f"k{i}", "2026-W44", 5) for i in range(30)]
    for r in calm:
        db.upsert_review(r)
    themes.append(ThemeRecord("calm", "run", "Investing", 30, [r.review_id for r in calm]))
    top = [t.label for t, _ in rank_by_volume(themes, db, iso_week="2026-W44", k=2)]
    # By volume the top 2 are Investing and Trading; the Support spike is news, so it
    # takes the slot of the calm theme, not of Trading (the week's biggest pain)
    assert top == ["Trading", "Customer Support"]


def test_week_mood_counts_every_review(themes, storage):
    m = week_mood(themes, storage, "2026-W49")
    assert (m.total, m.complaints, m.praise) == (24, 16, 8)
    assert m.prev_complaint_share is None


def test_voice_finds_praise_and_questions(tmp_path):
    db = Storage(str(tmp_path / "v.db"))
    rows = [
        _review("p1", "Love how simple the mutual fund SIP setup is, took me two minutes.", 5),
        _review("q1", "How do I download my tax P&L statement? I cannot find it anywhere.", 3),
        _review("c1", "App crashed at market open and my order failed again today.", 1),
    ]
    for r in rows:
        db.upsert_review(r)
    v = voice_snippets([ThemeRecord("t", "run", "X", 3, ["p1", "q1", "c1"])], db, "2026-W49")
    assert v["praise"][0].startswith("Love how simple")
    assert v["questions"][0].startswith("How do I download")


def test_note_fits_250_words():
    from app_review_insights.summarize.generate import note_word_count
    from app_review_insights.summarize.models import WeeklyNote, GeneratedAction
    from app_review_insights.summarize.render import render_markdown
    note = WeeklyNote(
        title="App Review Pulse — 2026-W50", iso_week="2026-W50",
        top_themes=["A", "B", "C"],
        theme_stats={k: {"total": 30, "complaints": 20, "praise": 10, "baseline": 15.0, "spike": False} for k in "ABC"},
        quotes=["word " * 28] * 3,
        actions=[GeneratedAction(action="word " * 22, theme_label=k) for k in "ABC"],
        note_prose="word " * 30, low_signal=False, run_id="r", generated_at="2026-12-13T10:00:00+00:00",
        mood={"total": 175, "avg_rating": 3.3, "complaints": 75, "praise": 80, "prev_complaint_share": 0.4},
        biggest_pain="A", users_praise="word " * 25, users_ask="word " * 25,
    )
    md = render_markdown(note, dashboard_url="https://x")
    assert "## Top themes" in md and "most complaints" in md and "## What users are saying" in md
    from app_review_insights.summarize.generate import fit_to_length
    fit_to_length(note, 250)
    assert note_word_count(note) <= 250
    assert note.actions[0].action.strip() and note.quotes[0].strip()


# --- pain points: specific problems, counted from real reviews -----------------
from app_review_insights.summarize.generate import find_pain_points  # noqa: E402
from app_review_insights.summarize.models import PainPointsResponse, PainPointGroup  # noqa: E402
from app_review_insights.summarize.select import complaint_pool  # noqa: E402


class _FakeGroq:
    def __init__(self, response):
        self.response, self.calls = response, 0

    def generate_structured(self, system, user, model):
        self.calls += 1
        return self.response


def _pain_db(tmp_path):
    db = Storage(str(tmp_path / "p.db"))
    rows = [_review(f"px{i}", f"Price does not refresh after the update, I have to reload the screen {i} times.", 1)
            for i in range(5)]
    rows += [_review(f"sx{i}", "Support never replies to my withdrawal ticket, it has been a week now.", 2)
             for i in range(3)]
    rows += [_review("gx", "Worst app ever, totally useless and a waste of time for everyone.", 1)]
    for r in rows:
        db.upsert_review(r)
    themes = [ThemeRecord("a", "run", "Trading Features", 4, [f"px{i}" for i in range(4)]),
              ThemeRecord("b", "run", "Customer Support", 4, ["px4"] + [f"sx{i}" for i in range(3)]),
              ThemeRecord("c", "run", "Overall Satisfaction", 1, ["gx"])]
    return db, themes


def test_pain_points_are_counted_from_reviews(tmp_path):
    db, themes = _pain_db(tmp_path)
    pool = complaint_pool(themes, db, "2026-W49", exclude=["Overall Satisfaction"])
    assert all(theme != "Overall Satisfaction" for _, theme in pool) and len(pool) == 8
    ids = {r.review_id: i for i, (r, _) in enumerate(pool)}
    price = [ids[f"px{i}"] for i in range(5)]
    support = [ids[f"sx{i}"] for i in range(3)]
    fake = _FakeGroq(PainPointsResponse(pain_points=[
        PainPointGroup(problem="Support never answers tickets", review_indices=support + [price[0]]),
        PainPointGroup(problem="Price stops refreshing after update.", review_indices=price + [price[1], 99]),
        PainPointGroup(problem="Too small", review_indices=[support[0]]),
    ]))
    pains = find_pain_points(pool, fake)
    # Largest first; a review counts once (price[0] went to the first group); bad indices dropped
    assert [p.problem for p in pains] == ["Support never answers tickets", "Price stops refreshing after update"]
    assert len(pains[0].review_ids) == 4 and len(pains[1].review_ids) == 4
    assert pains[1].theme == "Trading Features"  # majority theme of its reviews (3 of 4)
    assert pains[0].quote and validate_quote_substring(pains[0].quote, [r.text for r, _ in pool])


def test_pain_points_fall_back_quietly(tmp_path):
    db, themes = _pain_db(tmp_path)
    pool = complaint_pool(themes, db, "2026-W49", exclude=["Overall Satisfaction"])
    assert find_pain_points(pool, _FakeGroq(object())) == []
    assert find_pain_points(pool[:2], _FakeGroq(None)) == []


def test_mood_is_usual_unless_beyond_chance():
    from app_review_insights.summarize.select import WeekMood
    assert WeekMood(175, 3.3, 75, 100, None, 0.41, 12).status == "usual"     # 43% vs 41%
    assert WeekMood(175, 3.0, 95, 80, None, 0.41, 12).status == "above"      # 54% vs 41%
    assert WeekMood(175, 3.0, 95, 80, None, 0.41, 2).status == "no_baseline"


def test_clip_ends_at_a_clause():
    from app_review_insights.summarize.generate import _clip
    t = "Users like the simple interface, clear investment details and having stocks, funds and gold in one app."
    assert _clip(t, 12) == "Users like the simple interface, clear investment details and having stocks."
    assert _clip("short one", 12) == "short one"


def test_praise_quote_is_whole_and_not_a_question(tmp_path):
    from app_review_insights.summarize.select import select_quotes
    db = Storage(str(tmp_path / "q.db"))
    rows = [
        _review("p_q", "Groww Incident: can we trust our mutual funds dashboards after this week?", 5),
        _review("p_long", "Excellent app for investing, the interface is smooth and I can track every mutual fund "
                          "and stock I own without any trouble at all, really good.", 5),
        _review("p_ok", "Smooth app, easy to track my mutual funds and stocks in one simple place.", 5),
    ]
    for r in rows:
        db.upsert_review(r)
    theme = ThemeRecord("t", "run", "Investment Experience", 3, [r.review_id for r in rows])
    assert select_quotes([theme], db, max_length=100) == [
        "Smooth app, easy to track my mutual funds and stocks in one simple place."]


def test_fitter_shortens_llm_text_before_quotes():
    from app_review_insights.summarize.generate import fit_to_length, note_word_count
    from app_review_insights.summarize.models import WeeklyNote, GeneratedAction
    quote = "The app freezes on the order screen every morning at market open and my orders go in late."
    note = WeeklyNote(
        title="App Review Pulse — 2026-W50", iso_week="2026-W50", top_themes=["A", "B", "C"],
        theme_stats={k: {"total": 30, "complaints": 20, "praise": 10, "baseline": 15.0, "spike": False} for k in "ABC"},
        quotes=[quote] * 3,
        actions=[GeneratedAction(action="Fix the order screen, add retries, and tell users what happened " * 2,
                                 theme_label=k) for k in "ABC"],
        note_prose="Complaints are at their usual level, and the top pain point is a slow order screen " * 2,
        low_signal=False, run_id="r", generated_at="2026-12-13T10:00:00+00:00",
        mood={"total": 175, "avg_rating": 3.3, "complaints": 75, "praise": 80, "prev_complaint_share": 0.4},
        biggest_pain="A", users_praise="Users like the simple interface and easy tracking of funds " * 2,
        users_ask="Users ask how to add a family account and where charges are shown " * 2,
    )
    assert note_word_count(note) > 250
    fit_to_length(note, 250)
    assert note_word_count(note) <= 250
    assert note.quotes == [quote] * 3   # whole: the LLM's own text gave way first


def test_non_latin_script_is_not_quotable():
    assert not _is_quotable("మొడ్డల app ఎందుకురా మాకు యాడ్స్ ఇస్తారు కట్ చేస్తే పోదు")
    assert _is_quotable("The app freezes on the order screen every morning at market open.")


# --- the headline: what's different about this week ------------------------------

def _pp(problem, theme="Customer Support", n=5):
    from app_review_insights.summarize.models import PainPoint
    return PainPoint(problem=problem, theme=theme, review_ids=[f"r{i}" for i in range(n)], quote="")


def test_same_problem_matches_rewordings_only():
    from app_review_insights.summarize.select import same_problem
    assert same_problem("Customer support slow, no response", "Customer support gives no response or resolution")
    assert not same_problem("Cannot add family account", "Brokerage charges too high")


def test_whats_new_spike_first_then_new_problem_then_persistent():
    from app_review_insights.summarize.select import whats_new
    calm = {"Fees": {"complaints": 8, "baseline": 7.0, "spike": False}}
    prev = {"2026-W48": [{"problem": "Brokerage charges too high", "theme": "Fees And Charges"}],
            "2026-W47": [{"problem": "Customer support slow, no response", "theme": "Customer Support"}],
            "2026-W46": [{"problem": "Support never replies", "theme": "Customer Support"}]}
    spiking = {**calm, "Payments": {"complaints": 12, "baseline": 5.0, "spike": True}}
    assert whats_new(spiking, [], prev).kind == "spike"
    n = whats_new(calm, [_pp("Customer support gives no response"), _pp("Cannot add family account", "Accounts")],
                  prev)
    assert (n.kind, n.subject) == ("new_problem", "Cannot add family account")
    # Reworded beyond word overlap, but its theme was a pain point in 2 recent weeks: not new
    assert whats_new(calm, [_pp("Long call waits and chatbot replies lag")], prev).kind == "persistent"
    p = whats_new(calm, [_pp("Customer support slow, no response")], prev)
    assert (p.kind, p.subject) == ("persistent", "Customer Support")
    assert "2 of the previous 3 weeks" in p.detail
    assert whats_new(calm, [_pp("Anything")], {}).kind == "nothing"


def test_previous_pain_points_newest_run_per_week(tmp_path):
    import json
    from app_review_insights.storage.models import ArtifactRecord
    from app_review_insights.summarize.select import previous_pain_points
    db = Storage(str(tmp_path / "p.db"))
    for run, week, stage, problem in [("a", "2026-W47", "done", "old"), ("b", "2026-W47", "done", "newer"),
                                      ("c", "2026-W48", "summarize", "unfinished"), ("d", "2026-W49", "done", "same")]:
        db.get_or_create_run(run, week)
        with db._get_connection() as conn:
            conn.execute("UPDATE runs SET stage = ?, status = 'completed', timestamp = ? WHERE run_id = ?",
                         (stage, f"2026-12-0{ord(run) - 96} 10:00:00", run))
        db.save_artifact(ArtifactRecord(artifact_id=f"pains_{run}", run_id=run, artifact_type="pain_points",
                                        content=json.dumps([{"problem": problem, "theme": "T"}])))
    prev = previous_pain_points(db, "2026-W49")
    assert list(prev) == ["2026-W47"] and prev["2026-W47"][0]["problem"] == "newer"


def test_whats_new_uses_the_judge_when_given():
    from app_review_insights.summarize.select import whats_new
    calm = {"Fees": {"complaints": 8, "baseline": 7.0, "spike": False}}
    prev = {"2026-W48": [{"problem": "Money withheld on withdrawal", "theme": "Payments"}]}
    pains = [_pp("Withdrawals failing or stuck", "Payments"), _pp("Exit orders fail", "Trading")]
    seen = {}

    def judge(now, recent):
        seen["args"] = (now, recent)
        return 1

    n = whats_new(calm, pains, prev, judge=judge)
    assert (n.kind, n.subject) == ("new_problem", "Exit orders fail")
    assert seen["args"] == (["Withdrawals failing or stuck", "Exit orders fail"], ["Money withheld on withdrawal"])
    assert whats_new(calm, pains, prev, judge=lambda *_: -1).kind == "persistent"
    # A failed check (None) falls back to the word-and-theme rule
    assert whats_new(calm, pains, prev, judge=lambda *_: None).subject == "Withdrawals failing or stuck"


def test_previous_headlines_reads_the_line_after_the_numbers(tmp_path):
    from app_review_insights.storage.models import ArtifactRecord
    from app_review_insights.summarize.select import previous_headlines
    db = Storage(str(tmp_path / "h.db"))
    db.get_or_create_run("a", "2026-W48")
    with db._get_connection() as conn:
        conn.execute("UPDATE runs SET stage = 'done', status = 'completed' WHERE run_id = 'a'")
    md = ("# App Review Pulse — 2026-W48\nlink\n\n## This week\n**200 reviews · 3.4★**\n"
          "A normal week. Payments complaints spiked: withdrawals stuck.\n")
    db.save_artifact(ArtifactRecord(artifact_id="note_a", run_id="a", artifact_type="markdown_note", content=md))
    assert previous_headlines(db, "2026-W49") == ["A normal week. Payments complaints spiked: withdrawals stuck."]
