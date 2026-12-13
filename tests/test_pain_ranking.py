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
    assert quotes[1].startswith("The new layout hides my holdings")  # the complaint, not the praise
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
