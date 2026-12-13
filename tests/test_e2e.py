import pytest
import time
from unittest.mock import patch, MagicMock
from app_review_insights.config import Settings
from app_review_insights.ingest.base import RawReview
from app_review_insights.storage.db import Storage
from app_review_insights.orchestrate.pipeline import Pipeline
from app_review_insights.summarize.models import LLMNoteResponse, GeneratedAction
from datetime import datetime, timezone

__all__ = ["test_config", "temp_db", "mock_pipeline_deps", "generate_e2e_reviews"]

@pytest.fixture
def test_config():
    return Settings(
        app_id="com.test.app",
        groq_api_key="test_key",
        mcp_api_key="test",
        recipient_email="test@example.com",
        play_package_name="com.test.app",
        docs_mcp_endpoint="fake",
        gmail_mcp_endpoint="fake",
        google_doc_id="doc_cfg_1",
        window_weeks=12
    )

@pytest.fixture
def temp_db(tmp_path):
    db_path = tmp_path / "test.db"
    storage = Storage(str(db_path))
    yield storage
    if db_path.exists():
        db_path.unlink()

@pytest.fixture
def mock_pipeline_deps(test_config, temp_db):
    groq_client = MagicMock()
    docs_client = MagicMock()
    gmail_client = MagicMock()
    
    # Mock LLM generation
    llm_resp = LLMNoteResponse(
        note_prose="This is a golden run note.",
        actions=[
            GeneratedAction(action="Fix the login bug.", theme_label="Login Issues"),
            GeneratedAction(action="Improve the UI.", theme_label="UI UX"),
            GeneratedAction(action="Add dark mode.", theme_label="Feature Requests")
        ]
    )
    groq_client.generate_structured.return_value = llm_resp
    
    # Fake successful Doc and Draft creation
    docs_client.append_doc.return_value = "doc_cfg_1"
    gmail_client.create_draft.return_value = "draft_123"
    
    pipeline = Pipeline(
        config=test_config,
        storage=temp_db,
        groq_client=groq_client,
        docs_client=docs_client,
        gmail_client=gmail_client
    )
    return pipeline, groq_client, docs_client, gmail_client


def generate_e2e_reviews(count):
    reviews = []
    for i in range(count):
        reviews.append(RawReview(
            id=f"normal_{i}",
            source="test",
            title=f"Login Issues {i}",
            text=f"I am having login issues and the app crashes {i} very bad. Please fix the login bug.",
            rating=1,
            date=datetime.now(timezone.utc),
            version="1.0",
            author="Author",
            country="us"
        ))
        
    return reviews


@patch("app_review_insights.orchestrate.pipeline.AppStoreSource")
@patch("app_review_insights.orchestrate.pipeline.PlayStoreSource")
def test_e2e_golden(mock_play, mock_app, mock_pipeline_deps, temp_db):
    pipeline, groq_client, docs_client, gmail_client = mock_pipeline_deps
    
    # Provide the golden fixture data
    raw_reviews = generate_e2e_reviews(20) # 20 valid reviews
    
    # Add some violating reviews
    raw_reviews.extend([
        RawReview(id="short_1", source="test", title="Short", text="Too short", rating=1, date=datetime.now(timezone.utc), version="1", author="s1", country="us"),
        RawReview(id="emoji_1", source="test", title="Emoji", text="Good app 😀 with emoji here", rating=5, date=datetime.now(timezone.utc), version="1", author="e1", country="us"),
        RawReview(id="hindi_1", source="test", title="Hindi", text="यह एक अच्छा ऐप है", rating=5, date=datetime.now(timezone.utc), version="1", author="h1", country="us"),
        RawReview(id="pii_1", source="test", title="PII", text="My email is bad@example.com please contact me. I am very angry.", rating=1, date=datetime.now(timezone.utc), version="1", author="p1", country="us")
    ])
    
    mock_app.return_value.fetch.return_value = raw_reviews
    mock_play.return_value.fetch.side_effect = Exception("No Play Export") # Test Play Store absent path
    
    run_id = "e2e_golden_run"
    iso_week = "2026-W30"
    
    pipeline.run(run_id, iso_week)
    
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "done"
    assert chk.status == "completed"
    
    # 1. Assert Doc creation
    docs_client.append_doc.assert_called_once()
    gmail_client.create_draft.assert_called_once()
    
    # 2. Check the local markdown artifact
    artifact = temp_db.get_artifact(f"note_{run_id}")
    assert artifact is not None
    assert "*Note: Play Store data was unavailable for this run.*" in artifact.content # #113
    
    # 3. Verify PII is scrubbed from the final note (if it got clustered, which it shouldn't be anyway, but just in case)
    assert "bad@example.com" not in artifact.content
    
    # 4. Check that short, emoji, hindi were dropped
    # filter_audit should contain them
    conn = temp_db._get_connection()
    c = conn.cursor()
    c.execute("SELECT count(*) FROM filter_audit WHERE review_id IN ('short_1', 'emoji_1', 'hindi_1')")
    audit_count = c.fetchone()[0]
    assert audit_count == 3
    
    # 5. Check Idempotency
    # Run again, should immediately return and not call anything new
    docs_client.reset_mock()
    gmail_client.reset_mock()
    pipeline.run(run_id, iso_week)
    
    docs_client.append_doc.assert_not_called()
    docs_client.update_doc.assert_not_called()
    gmail_client.create_draft.assert_not_called()
    gmail_client.update_draft.assert_not_called()


@patch("app_review_insights.orchestrate.pipeline.AppStoreSource")
@patch("app_review_insights.orchestrate.pipeline.PlayStoreSource")
def test_load_few_thousand(mock_play, mock_app, mock_pipeline_deps, temp_db):
    # Test that the pipeline can process a few thousand reviews reasonably fast (< 10 min, which in unit test time should be sub-second since Groq/Embeddings are mocked)
    pipeline, _, _, _ = mock_pipeline_deps
    
    raw_reviews = generate_e2e_reviews(3000)
    mock_app.return_value.fetch.return_value = raw_reviews
    mock_play.return_value.fetch.return_value = []
    
    run_id = "load_run"
    iso_week = "2026-W31"
    
    start_time = time.time()
    pipeline.run(run_id, iso_week)
    end_time = time.time()
    
    assert (end_time - start_time) < 10 # Since it's mocked, it should be well under 10 seconds. Real 10 min is for live run.
    
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "done"

@patch("app_review_insights.orchestrate.pipeline.AppStoreSource")
@patch("app_review_insights.orchestrate.pipeline.PlayStoreSource")
def test_both_sources_empty(mock_play, mock_app, mock_pipeline_deps, temp_db):
    pipeline, _, docs_client, gmail_client = mock_pipeline_deps
    
    mock_app.return_value.fetch.return_value = []
    mock_play.return_value.fetch.side_effect = Exception("No play export")
    
    run_id = "empty_run"
    iso_week = "2026-W32"
    
    pipeline.run(run_id, iso_week)
    
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "done"
    
    # Should generate a "No data" note
    artifact = temp_db.get_artifact(f"note_{run_id}")
    assert artifact is not None
    assert "No reviews available" in artifact.content or "Low review volume" in artifact.content
    
    docs_client.append_doc.assert_called_once()
    gmail_client.create_draft.assert_called_once()
