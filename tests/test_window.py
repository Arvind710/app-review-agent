import pytest
from datetime import datetime
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ReviewRecord
from app_review_insights.config import Settings
from app_review_insights.window.select import get_windowed_reviews

from tempfile import NamedTemporaryFile
import os

@pytest.fixture
def storage():
    # Use temporary file for SQLite database
    with NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    store = Storage(db_path=db_path)
    yield store
    
    os.remove(db_path)

@pytest.fixture
def run_date():
    return datetime(2026, 7, 10, 12, 0, 0)

@pytest.fixture
def config():
    return Settings(
        app_id="test",
        groq_api_key="test",
        mcp_api_key="test",
        recipient_email="test@test.com",
        window_weeks=12,
        low_signal_threshold=3
    )

def _make_review(review_id: str, date_str: str) -> ReviewRecord:
    return ReviewRecord(
        review_id=review_id,
        source="app_store",
        original_id=review_id,
        title="Title",
        text="Text",
        rating=5,
        review_date=date_str,
        app_version="1.0",
        storefront="us",
        locale="en-US"
    )

def test_window_subset(storage, run_date, config):
    # Insert reviews spanning > 12 weeks
    # Run date is 2026-07-10
    # 12 weeks before is 2026-04-17
    
    in_window_1 = _make_review("1", "2026-07-09T00:00:00")
    in_window_2 = _make_review("2", "2026-04-18T00:00:00")
    out_window_1 = _make_review("3", "2026-04-10T00:00:00")
    out_window_2 = _make_review("4", "2026-01-01T00:00:00")
    
    storage.upsert_review(in_window_1)
    storage.upsert_review(in_window_2)
    storage.upsert_review(out_window_1)
    storage.upsert_review(out_window_2)
    
    valid, is_low_signal = get_windowed_reviews(storage, run_date, config)
    
    assert len(valid) == 2
    ids = [r.review_id for r in valid]
    assert "1" in ids
    assert "2" in ids
    
    # is_low_signal should be True since valid is 2 and threshold is 3
    assert is_low_signal is True

def test_low_signal_flag(storage, run_date, config):
    # Insert exactly 3 reviews
    storage.upsert_review(_make_review("1", "2026-07-01T00:00:00"))
    storage.upsert_review(_make_review("2", "2026-07-02T00:00:00"))
    storage.upsert_review(_make_review("3", "2026-07-03T00:00:00"))
    
    valid, is_low_signal = get_windowed_reviews(storage, run_date, config)
    
    assert len(valid) == 3
    assert is_low_signal is False # We met the threshold of 3

def test_zero_in_window(storage, run_date, config):
    valid, is_low_signal = get_windowed_reviews(storage, run_date, config)
    assert len(valid) == 0
    assert is_low_signal is True

def test_future_date(storage, run_date, config):
    # run_date is 2026-07-10
    in_window = _make_review("1", "2026-07-09T00:00:00")
    future = _make_review("2", "2026-08-01T00:00:00")
    
    storage.upsert_review(in_window)
    storage.upsert_review(future)
    
    valid, is_low_signal = get_windowed_reviews(storage, run_date, config)
    
    # The future review should be excluded
    assert len(valid) == 1
    assert valid[0].review_id == "1"

def test_c9_window(storage, run_date, config):
    # Test window clamping logic just to be extra sure (even though pydantic handles it,
    # the function has a guard)
    
    config.window_weeks = 7 # Pretend pydantic allowed it
    
    # 8 weeks before 2026-07-10 is 2026-05-15
    in_window_8wk = _make_review("1", "2026-05-16T00:00:00")
    out_window_8wk = _make_review("2", "2026-05-10T00:00:00")
    
    storage.upsert_review(in_window_8wk)
    storage.upsert_review(out_window_8wk)
    
    valid, is_low_signal = get_windowed_reviews(storage, run_date, config)
    # The function should clamp 7 to 8, so both 5-16 is in, 5-10 is out
    assert len(valid) == 1
    assert valid[0].review_id == "1"
    
    # Test clamp 13 to 12
    config.window_weeks = 13
    # 12 weeks before 2026-07-10 is 2026-04-17
    in_window_12wk = _make_review("3", "2026-04-18T00:00:00")
    out_window_12wk = _make_review("4", "2026-04-10T00:00:00")
    
    storage.upsert_review(in_window_12wk)
    storage.upsert_review(out_window_12wk)
    
    valid, is_low_signal = get_windowed_reviews(storage, run_date, config)
    # 1 is in, 2 is IN (since it's 2026-05-10, > 2026-04-17). 3 is in, 4 is out.
    assert len(valid) == 3
    ids = [r.review_id for r in valid]
    assert "1" in ids
    assert "2" in ids
    assert "3" in ids
