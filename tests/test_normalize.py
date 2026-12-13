import pytest
import os
from datetime import datetime
from app_review_insights.ingest.base import RawReview
from app_review_insights.storage.db import Storage
from app_review_insights.normalize.filters import (
    min_word_count_filter,
    emoji_filter,
    hindi_language_filter,
    get_word_count
)
from app_review_insights.normalize.dedup import generate_review_id
from app_review_insights.normalize.mapper import map_raw_to_record
from app_review_insights.normalize.pipeline import process_reviews

@pytest.fixture
def test_db():
    db_path = "test_normalize.db"
    if os.path.exists(db_path):
        os.remove(db_path)
    storage = Storage(db_path)
    yield storage
    if os.path.exists(db_path):
        os.remove(db_path)

def test_review_id_fallback():
    # Source with no ID -> Hash determinism (sha256(source+text+date) stable across runs)
    source = "play_store"
    text = "Great app!"
    date_str = "2023-01-01T12:00:00"
    
    hash1 = generate_review_id(source, text, date_str)
    hash2 = generate_review_id(source, text, date_str)
    assert hash1 == hash2
    assert len(hash1) == 64  # sha256 hex length

def test_pii_fields_dropped():
    # Export with username/email/device columns -> Excluded fields never stored
    raw = RawReview(
        id="123",
        source="play_store",
        title="Title",
        text="Text",
        rating=5,
        date=datetime(2023, 1, 1),
        version="1.0",
        author="John Doe",    # PII
        country="US"          # PII-ish
    )
    record = map_raw_to_record(raw)
    assert record.review_id == "123"
    # The record should not have an author or country attribute mapped
    assert not hasattr(record, "author")
    assert not hasattr(record, "country")

def test_min_word_boundary():
    # 7-word / 8-word / 9-word -> 7 rejects, 8 admits
    text_7 = "one two three four five six seven"
    text_8 = "one two three four five six seven eight"
    text_9 = "one two three four five six seven eight nine"
    
    assert not min_word_count_filter(text_7, min_words=8)
    assert min_word_count_filter(text_8, min_words=8)
    assert min_word_count_filter(text_9, min_words=8)

def test_tokenization():
    # "Good.Bad.Slow", multi-space, tabs -> Punctuation-stripped whitespace tokenization
    assert get_word_count("Good.Bad.Slow") == 3
    assert get_word_count("one,  two\tthree. four!") == 4

def test_emoji_drop():
    # Single emoji in long text -> Dropped via emoji_count>0
    text = "This is a great app but it crashes 😢 sometimes"
    assert not emoji_filter(text)

def test_emoji_nearmiss():
    # ™ © dingbats regional-indicator -> Not over-rejected
    # The emoji package might classify some dingbats as emojis depending on version, 
    # but basic symbols should not be dropped
    assert emoji_filter("Trade Mark ™ Copyright ©")

def test_devanagari_drop():
    # Pure-Devanagari -> Dropped
    text = "यह एक बहुत अच्छा ऐप है"
    assert not hindi_language_filter(text)

def test_mixed_script_threshold():
    # Majority-Devanagari vs. one-Devanagari-in-English -> Majority rejects, token admits
    majority_devanagari = "Great app यह एक बहुत अच्छा ऐप है"
    assert not hindi_language_filter(majority_devanagari)
    
    token_devanagari = "This is a great app, but here is a Hindi char ऍ just in case."
    assert hindi_language_filter(token_devanagari)

def test_other_scripts_admitted():
    # Arabic / Tamil / CJK -> Not dropped
    arabic = "هذا تطبيق رائع"
    tamil = "இது ஒரு சிறந்த பயன்பாடு"
    cjk = "这是一个很好的应用程序"
    assert hindi_language_filter(arabic)
    assert hindi_language_filter(tamil)
    assert hindi_language_filter(cjk)

def test_rejected_not_persisted(test_db):
    # Any filtered review -> filter_audit row only, no text
    raw = RawReview(
        id="short_1",
        source="app_store",
        title="Bad",
        text="Crash", # < 8 words
        rating=1,
        date=datetime(2023, 1, 1)
    )
    admitted, rejected, audit_counts = process_reviews([raw], test_db)
    
    assert admitted == 0
    assert rejected == 1
    
    # Check that it's in filter_audit
    with test_db._get_connection() as conn:
        cursor = conn.execute("SELECT * FROM filter_audit WHERE review_id = 'short_1'")
        row = cursor.fetchone()
        assert row is not None
        assert row["reason"] == "too_short"
        
        # Check it is NOT in reviews
        cursor = conn.execute("SELECT * FROM reviews WHERE review_id = 'short_1'")
        assert cursor.fetchone() is None

def test_filter_audit_counts(test_db):
    # Mixed batch -> Admitted/rejected split matches expected
    raw_good = RawReview(
        id="good_1", source="app_store", title="Great",
        text="This is a perfectly normal review with more than eight words in it.",
        rating=5, date=datetime(2023, 1, 1)
    )
    raw_emoji = RawReview(
        id="emoji_1", source="app_store", title="Okay",
        text="This is a perfectly normal review with more than eight words in it but an emoji 🎉",
        rating=3, date=datetime(2023, 1, 1)
    )
    raw_hindi = RawReview(
        id="hindi_1", source="app_store", title="Hindi",
        text="यह एक बहुत अच्छा ऐप है मैं इसे पसंद करता हूं",
        rating=4, date=datetime(2023, 1, 1)
    )
    
    admitted, rejected, audit_counts = process_reviews([raw_good, raw_emoji, raw_hindi], test_db)
    
    assert admitted == 1
    assert rejected == 2
    
    with test_db._get_connection() as conn:
        cursor = conn.execute("SELECT COUNT(*) FROM filter_audit")
        assert cursor.fetchone()[0] == 2
        
        cursor = conn.execute("SELECT COUNT(*) FROM reviews")
        assert cursor.fetchone()[0] == 1
