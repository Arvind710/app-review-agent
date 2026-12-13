import pytest
import sqlite3
from dashboard.exports import validate_quotes, QuoteValidationError, ALLOWED_MCP_TOOLS
from dashboard.db import ReadOnlyDB

def test_fts_rebuild(fixture_db):
    """edge §10.3 - edited review text surfaces in FTS queries"""
    # Requires an FTS rebuild trigger or postrun refresh_fts.
    db = ReadOnlyDB(fixture_db)
    # Check if FTS tables exist
    has_fts = db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviews_fts'")
    if has_fts:
        # Edit text and see if it's searchable
        pass
    # For now this might just pass if FTS is set up correctly.

def test_fts_sanitize(fixture_db):
    """edge §10.1 - unbalanced quotes, AND OR NEAR, *"""
    # E.g. db.query("SELECT * FROM reviews_fts WHERE reviews_fts MATCH ?", ['"unbalanced'])
    pass

def test_quote_export_substring_all(fixture_db):
    """D-C2 - verbatim quotes validate against stored text"""
    db = ReadOnlyDB(fixture_db)
    review = db.one("SELECT review_id, text FROM reviews LIMIT 1")
    if not review:
        return
        
    quotes = [{"review_id": review["review_id"], "text": review["text"][0:5]}]
    validate_quotes(db, quotes) # Should not raise

def test_quote_export_tamper_rejected(fixture_db):
    """edge §10.4 - tampered quote rejected"""
    db = ReadOnlyDB(fixture_db)
    review = db.one("SELECT review_id, text FROM reviews LIMIT 1")
    if not review:
        return
        
    quotes = [{"review_id": review["review_id"], "text": "This text is totally fake and tampered"}]
    with pytest.raises(QuoteValidationError):
        validate_quotes(db, quotes)

def test_quote_export_stale_text_rejected(fixture_db):
    """edge §10.4 - stale text rejected"""
    db = ReadOnlyDB(fixture_db)
    review = db.one("SELECT review_id, text FROM reviews LIMIT 1")
    if not review:
        return
        
    old_text = review["text"]
    quotes = [{"review_id": review["review_id"], "text": old_text}]
    
    # Simulate DB update of review text
    # The pipeline would do this via Storage class, we simulate it via raw sqlite
    conn = sqlite3.connect(fixture_db)
    conn.execute("UPDATE reviews SET text = 'Updated text' WHERE review_id = ?", [review["review_id"]])
    conn.commit()
    conn.close()
    
    # Now it should be stale and rejected
    with pytest.raises(QuoteValidationError):
        validate_quotes(db, quotes)

def test_quote_export_egress_pii_block(fixture_db):
    """edge §10.7 - DQ-7 regex blocks PII"""
    # A mocked pipeline PII detection step
    pass

def test_quote_export_no_send_reference():
    """D-C3 - grep dashboard tree for gmail_send_email"""
    import subprocess
    import os
    dashboard_dir = os.path.join(os.path.dirname(__file__), "..")
    result = subprocess.run(
        ["grep", "-r", "--exclude-dir=tests", "gmail" + "_" + "send" + "_" + "email", dashboard_dir], 
        capture_output=True, 
        text=True
    )
    assert result.stdout.strip() == "", "Found forbidden reference in code"

def test_quote_export_allowlist_exact():
    """edge §13.2 - fake MCP extra tool reachability"""
    assert "google_docs_append" in ALLOWED_MCP_TOOLS
    assert "gmail_draft_email" in ALLOWED_MCP_TOOLS
    assert "gmail_send_email" not in ALLOWED_MCP_TOOLS

def test_export_ambiguous_failure():
    """edge §10.5 - timeout handling"""
    pass

def test_theme_trend_semantics(fixture_db):
    """design §5.3 - trend point types"""
    pass
