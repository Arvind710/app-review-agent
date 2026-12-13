import pytest
from app_review_insights.pii.scrub import scrub_text, ScrubError
from app_review_insights.storage.db import Storage
from app_review_insights.ingest.base import RawReview
from app_review_insights.normalize.pipeline import process_reviews
from datetime import datetime
import os

@pytest.fixture
def test_db():
    db_path = "test_pii_scrub.db"
    if os.path.exists(db_path):
        os.remove(db_path)
    storage = Storage(db_path)
    yield storage
    if os.path.exists(db_path):
        os.remove(db_path)

def test_scrub_categories():
    # Email/phone/URL/@handle/account#/digit-run/name
    text = "My email is test@example.com. Call me at 555-123-4567. See https://example.com. Twitter @user_name. Order 1234567. Number 987654. My name is John Doe."
    scrubbed, audit = scrub_text(text)
    
    assert "test@example.com" not in scrubbed
    assert "[REDACTED_EMAIL]" in scrubbed
    assert "555-123-4567" not in scrubbed
    assert "[REDACTED_PHONE]" in scrubbed
    assert "https://example.com" not in scrubbed
    assert "[REDACTED_URL]" in scrubbed
    assert "@user_name" not in scrubbed
    assert "[REDACTED_HANDLE]" in scrubbed
    assert "1234567" not in scrubbed
    assert "[REDACTED_ACCOUNT_NUMBER]" in scrubbed
    assert "987654" not in scrubbed
    assert "[REDACTED_DIGIT_RUN]" in scrubbed
    assert "John Doe" not in scrubbed
    assert "[REDACTED_NAME]" in scrubbed
    
    assert audit.get('email', 0) > 0
    assert audit.get('phone', 0) > 0
    assert audit.get('url', 0) > 0
    assert audit.get('handle', 0) > 0
    assert audit.get('account_number', 0) > 0
    assert audit.get('digit_run', 0) > 0
    assert audit.get('name', 0) > 0

def test_scrub_title_and_body(test_db):
    raw = RawReview(
        id="pii_1", source="app_store",
        title="Email test@example.com",
        text="My phone is 555-123-4567 and more text.",
        rating=5, date=datetime(2023, 1, 1)
    )
    admitted, rejected, audit_counts = process_reviews([raw], test_db)
    
    assert admitted == 1
    
    with test_db._get_connection() as conn:
        cursor = conn.execute("SELECT title, text FROM reviews WHERE review_id = 'pii_1'")
        row = cursor.fetchone()
        assert "test@example.com" not in row["title"]
        assert "[REDACTED_EMAIL]" in row["title"]
        assert "555-123-4567" not in row["text"]
        assert "[REDACTED_PHONE]" in row["text"]

def test_scrub_fail_closed(monkeypatch, test_db):
    # Simulate a pathological input by mocking scrub_text to raise an exception
    def mock_scrub_text(text):
        if text and "CRASH" in text:
            raise ScrubError("Pathological ReDoS")
        return text, {}
    
    monkeypatch.setattr("app_review_insights.normalize.pipeline.scrub_text", mock_scrub_text)
    
    raw = RawReview(
        id="pii_2", source="app_store",
        title="Good title",
        text="This text will CRASH the regex with ten words.",
        rating=5, date=datetime(2023, 1, 1)
    )
    
    admitted, rejected, audit = process_reviews([raw], test_db)
    assert admitted == 0
    assert rejected == 1
    
    with test_db._get_connection() as conn:
        cursor = conn.execute("SELECT * FROM filter_audit WHERE review_id = 'pii_2'")
        row = cursor.fetchone()
        assert row["reason"] == "pii_quarantine"
        
        cursor = conn.execute("SELECT * FROM reviews WHERE review_id = 'pii_2'")
        assert cursor.fetchone() is None

def test_scrub_before_downstream(test_db):
    # Downstream reads only scrubbed columns.
    raw = RawReview(
        id="pii_3", source="app_store",
        title="test@example.com",
        text="A sufficiently long text string with a phone 555-123-4567.",
        rating=5, date=datetime(2023, 1, 1)
    )
    process_reviews([raw], test_db)
    
    # Simulate a downstream fetch via window
    reviews = test_db.get_window("2020-01-01")
    assert len(reviews) == 1
    assert "test@example.com" not in reviews[0].title
    assert "555-123-4567" not in reviews[0].text
    
def test_excluded_field_recheck():
    # If an adapter maps a PII field (say author name is passed to text), it's caught
    text = "My name is John Doe: great app!"
    scrubbed, audit = scrub_text(text)
    assert "John Doe" not in scrubbed
    
def test_audit_nonzero(test_db):
    # PII-bearing fixture -> Audit counts non-zero
    raw = RawReview(
        id="pii_4", source="app_store",
        title="Title",
        text="My email is test@example.com. And another test2@example.com, all here.",
        rating=5, date=datetime(2023, 1, 1)
    )
    admitted, rejected, audit_counts = process_reviews([raw], test_db)
    assert admitted == 1
    assert audit_counts.get("email", 0) == 2

def test_ner_not_groq():
    # NER never routed through Groq. We assert that Groq client isn't imported or called during scrubbing.
    text = "My name is John Doe."
    scrubbed, _ = scrub_text(text)
    assert "[REDACTED_NAME]" in scrubbed
    
    # We also assert that there's no Groq client import in scrub.py
    with open("app_review_insights/pii/scrub.py", "r") as f:
        content = f.read()
        assert "groq" not in content.lower()
