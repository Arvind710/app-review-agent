"""A run for a past week must analyse that week's reviews, not today's."""
from datetime import datetime, timezone

from app_review_insights.orchestrate.pipeline import Pipeline


def test_as_of_is_end_of_a_past_week():
    now = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)
    assert Pipeline.as_of("2026-W29", now) == datetime(2026, 7, 19, 23, 59, 59, tzinfo=timezone.utc)


def test_as_of_is_now_for_the_current_week():
    now = datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc)  # Thursday of W50
    assert Pipeline.as_of("2026-W50", now) == now


def test_play_source_stops_paging_past_the_window(monkeypatch):
    from app_review_insights.ingest import play_store
    calls = []

    def fake_reviews(*a, continuation_token=None, **k):
        calls.append(continuation_token)
        page = len(calls)
        # page 1: inside the window; page 2: already older than the window
        day = 15 if page == 1 else 1
        return [{"reviewId": f"r{page}", "content": "x", "score": 1, "at": datetime(2026, 7, day)}], f"tok{page}"

    monkeypatch.setattr(play_store, "reviews", fake_reviews)
    src = play_store.PlayStoreSource("pkg", ["in"], max_pages=50)
    out = src.fetch(datetime(2026, 7, 13), datetime(2026, 7, 19, 23, 59))
    assert len(calls) == 2 and [r.id for r in out] == ["r1"]
