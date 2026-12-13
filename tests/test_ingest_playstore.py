import pytest
import csv
from datetime import datetime, timedelta
from unittest.mock import patch
from app_review_insights.ingest.play_store import PlayStoreSource
from app_review_insights.ingest.file_import import FileImporter

@pytest.fixture
def base_window():
    end = datetime(2026, 7, 10, 12, 0, 0)
    start = end - timedelta(days=84)  # 12 weeks
    return start, end

def test_play_no_package_name(base_window, caplog):
    """Without a package name, the source skips cleanly with a warning."""
    start, end = base_window
    source = PlayStoreSource(play_package_name="", storefronts=["in"])
    reviews = source.fetch(start, end)

    assert reviews == []
    assert "No Play Store package name configured" in caplog.text

def test_play_scraper_error_nonfatal(base_window, caplog):
    """A scraper failure on one storefront logs and returns what it has."""
    start, end = base_window
    source = PlayStoreSource(play_package_name="com.app", storefronts=["in"])

    with patch("app_review_insights.ingest.play_store.reviews", side_effect=RuntimeError("boom")):
        result = source.fetch(start, end)

    assert result == []
    assert "Error fetching from Play Store in" in caplog.text

def test_play_window_filter(base_window):
    """Reviews outside the window are dropped; in-window ones are mapped."""
    start, end = base_window
    source = PlayStoreSource(play_package_name="com.app", storefronts=["in"])

    rows = [
        {"reviewId": "r1", "content": "in window", "score": 5,
         "at": end - timedelta(days=1), "reviewCreatedVersion": "1.0", "userName": "a"},
        {"reviewId": "r2", "content": "too old", "score": 3,
         "at": start - timedelta(days=1), "reviewCreatedVersion": "1.0", "userName": "b"},
    ]
    with patch("app_review_insights.ingest.play_store.reviews", return_value=(rows, None)):
        result = source.fetch(start, end)

    assert [r.id for r in result] == ["r1"]
    assert result[0].source == "play_store_in"

def test_csv_missing_required_columns(tmp_path):
    csv_path = tmp_path / "reviews.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Package Name", "Review Title", "Star Rating"])
        writer.writerow(["com.app", "Great", "5"])

    with pytest.raises(ValueError, match="CSV missing required columns"):
        list(FileImporter.read_csv_stream(str(csv_path), required_cols=["Review Text"]))

def test_large_export_stream(tmp_path):
    # Test that read_csv_stream actually yields (is a generator)
    csv_path = tmp_path / "stream.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Col1"])
        writer.writerow(["Val1"])
        writer.writerow(["Val2"])

    stream = FileImporter.read_csv_stream(str(csv_path))
    import types
    assert isinstance(stream, types.GeneratorType)

    rows = list(stream)
    assert len(rows) == 2
    assert rows[0]["Col1"] == "Val1"
