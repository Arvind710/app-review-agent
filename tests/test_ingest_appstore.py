import pytest
import responses
from datetime import datetime, timedelta
from app_review_insights.ingest.app_store import AppStoreSource

@pytest.fixture
def base_window():
    end = datetime(2026, 7, 10, 12, 0, 0)
    start = end - timedelta(days=84) # 12 weeks
    return start, end

@responses.activate
def test_appstore_parse(base_window):
    start, end = base_window
    responses.add(
        responses.GET,
        "https://itunes.apple.com/us/rss/customerreviews/page=1/id=123/sortby=mostrecent/json",
        json={
            "feed": {
                "entry": [
                    {"im:rating": {"label": "5"}}, # Meta entry
                    {
                        "im:rating": {"label": "4"},
                        "updated": {"label": "2026-07-09T10:00:00-07:00"},
                        "id": {"label": "rev1"},
                        "title": {"label": "Great"},
                        "content": {"label": "Love it"},
                        "im:version": {"label": "1.0"},
                        "author": {"name": {"label": "User1"}}
                    }
                ]
            }
        },
        status=200
    )
    
    source = AppStoreSource("123", ["us"])
    reviews = source.fetch(start, end)
    
    assert len(reviews) == 1
    assert reviews[0].id == "rev1"
    assert reviews[0].rating == 4
    assert reviews[0].source == "app_store_us"
    assert reviews[0].title == "Great"
    assert reviews[0].text == "Love it"

@responses.activate
def test_appstore_pagination_cap(base_window):
    start, end = base_window
    
    # Page 1 returns old reviews (before window start)
    responses.add(
        responses.GET,
        "https://itunes.apple.com/us/rss/customerreviews/page=1/id=123/sortby=mostrecent/json",
        json={
            "feed": {
                "entry": [
                    {"im:rating": {"label": "5"}},
                    {
                        "im:rating": {"label": "4"},
                        "updated": {"label": "2025-01-01T10:00:00-07:00"}, # Old
                    }
                ]
            }
        },
        status=200
    )
    
    source = AppStoreSource("123", ["us"])
    reviews = source.fetch(start, end)
    
    # Should stop on first page and return empty (since exhausted before window)
    assert len(reviews) == 0

@responses.activate
def test_appstore_empty(base_window):
    start, end = base_window
    responses.add(
        responses.GET,
        "https://itunes.apple.com/us/rss/customerreviews/page=1/id=123/sortby=mostrecent/json",
        json={"feed": {}},
        status=200
    )
    
    source = AppStoreSource("123", ["us"])
    reviews = source.fetch(start, end)
    assert len(reviews) == 0

@responses.activate
def test_appstore_malformed(base_window, caplog):
    start, end = base_window
    
    # Simulate HTML error page instead of JSON
    responses.add(
        responses.GET,
        "https://itunes.apple.com/us/rss/customerreviews/page=1/id=123/sortby=mostrecent/json",
        body="<html><body>Gateway Timeout</body></html>",
        status=504
    )
    
    source = AppStoreSource("123", ["us"])
    # By default, max_retries is 3
    reviews = source.fetch(start, end)
    
    assert len(reviews) == 0
    # Should log the gap/failure, but not crash
    assert "Failed to fetch from storefront us" in caplog.text

@responses.activate
def test_storefront_isolation(base_window, caplog):
    start, end = base_window
    
    responses.add(
        responses.GET,
        "https://itunes.apple.com/bad/rss/customerreviews/page=1/id=123/sortby=mostrecent/json",
        status=500
    )
    
    responses.add(
        responses.GET,
        "https://itunes.apple.com/good/rss/customerreviews/page=1/id=123/sortby=mostrecent/json",
        json={
            "feed": {
                "entry": [
                    {"im:rating": {"label": "5"}},
                    {
                        "im:rating": {"label": "5"},
                        "updated": {"label": "2026-07-09T10:00:00-07:00"},
                        "author": {"name": {"label": "User2"}}
                    }
                ]
            }
        },
        status=200
    )
    
    source = AppStoreSource("123", ["bad", "good"])
    reviews = source.fetch(start, end)
    
    assert len(reviews) == 1
    assert "Failed to fetch from storefront bad" in caplog.text
