import pytest
import sqlite3
import os
from tempfile import NamedTemporaryFile

from app_review_insights.storage import (
    Storage,
    ReviewRecord,
    FilterAuditRecord,
)

@pytest.fixture
def storage():
    with NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    storage = Storage(db_path=db_path)
    yield storage
    
    os.remove(db_path)

def test_schema_from_clean(storage):
    """test_schema_from_clean: Fresh DB -> All tables exist."""
    with sqlite3.connect(storage.db_path) as conn:
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cursor.fetchall()}
    
    expected_tables = {'reviews', 'runs', 'themes', 'artifacts', 'llm_usage', 'filter_audit'}
    assert expected_tables.issubset(tables)

def test_upsert_idempotent(storage):
    """test_upsert_idempotent: Two writes with same review_id -> Update not insert; count stays 1."""
    review1 = ReviewRecord(
        review_id="r1", source="app_store", original_id="o1",
        title="Great", text="Loved it", rating=5, review_date="2023-10-01",
        app_version="1.0", storefront="us", locale="en-US"
    )
    storage.upsert_review(review1)
    
    with sqlite3.connect(storage.db_path) as conn:
        cursor = conn.execute("SELECT COUNT(*) FROM reviews")
        assert cursor.fetchone()[0] == 1
    
    review2 = ReviewRecord(
        review_id="r1", source="app_store", original_id="o1",
        title="Great Update", text="Loved it even more", rating=5, review_date="2023-10-01",
        app_version="1.1", storefront="us", locale="en-US"
    )
    storage.upsert_review(review2)
    
    with sqlite3.connect(storage.db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute("SELECT * FROM reviews")
        rows = cursor.fetchall()
        assert len(rows) == 1
        assert rows[0]['title'] == "Great Update"
        assert rows[0]['text'] == "Loved it even more"
        assert rows[0]['app_version'] == "1.1"

def test_usage_roundtrip(storage):
    """test_usage_roundtrip: log_usage then get_usage_since -> Values queryable and correct."""
    storage.log_usage(minute_bucket="2023-10-01T10:00", day_bucket="2023-10-01", tokens_used=150, request_count=1)
    storage.log_usage(minute_bucket="2023-10-01T10:00", day_bucket="2023-10-01", tokens_used=200, request_count=2)
    storage.log_usage(minute_bucket="2023-10-01T10:01", day_bucket="2023-10-01", tokens_used=100, request_count=1)
    storage.log_usage(minute_bucket="2023-10-02T10:01", day_bucket="2023-10-02", tokens_used=50, request_count=1)
    
    # Check minute bucket
    t, r = storage.get_usage_since('minute_bucket', "2023-10-01T10:00")
    assert t == 350
    assert r == 3
    
    # Check day bucket
    t, r = storage.get_usage_since('day_bucket', "2023-10-01")
    assert t == 450
    assert r == 4

def test_filter_audit_no_text(storage):
    """test_filter_audit_no_text: Rejected review row -> Only id/hash + reason; no excluded text."""
    audit = FilterAuditRecord(review_id="r_rej_1", reason="too_short")
    storage.save_filter_audit(audit)
    
    with sqlite3.connect(storage.db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute("SELECT * FROM filter_audit WHERE review_id = 'r_rej_1'")
        row = cursor.fetchone()
        assert row is not None
        assert row['reason'] == "too_short"
        
        # Verify schema doesn't have text columns
        cursor = conn.execute("PRAGMA table_info(filter_audit)")
        columns = [col[1] for col in cursor.fetchall()]
        assert 'text' not in columns
        assert 'title' not in columns
        
    # Also verify it wasn't saved in reviews table
    with sqlite3.connect(storage.db_path) as conn:
        cursor = conn.execute("SELECT COUNT(*) FROM reviews WHERE review_id = 'r_rej_1'")
        assert cursor.fetchone()[0] == 0
