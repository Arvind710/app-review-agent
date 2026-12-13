import pytest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from app_review_insights.config import Settings
from app_review_insights.storage.db import Storage
from app_review_insights.orchestrate.pipeline import Pipeline
from app_review_insights.llm.errors import GroqBudgetExceeded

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
        google_doc_id="doc_cfg_1"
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
    
    # Fake successful Doc append and Draft creation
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

@patch("app_review_insights.orchestrate.pipeline.get_windowed_reviews")
@patch("app_review_insights.orchestrate.pipeline.process_reviews")
@patch("app_review_insights.orchestrate.pipeline.AppStoreSource")
@patch("app_review_insights.orchestrate.pipeline.PlayStoreSource")
@patch("app_review_insights.orchestrate.pipeline.ClusterAssigner")
@patch("app_review_insights.orchestrate.pipeline.generate_weekly_note")
@patch("app_review_insights.orchestrate.pipeline.render_markdown")
@patch("app_review_insights.orchestrate.pipeline.generate_email_content")
def test_resume_after_cluster(
    mock_email, mock_render, mock_gen, mock_assigner, mock_play, mock_app, mock_process, mock_window,
    mock_pipeline_deps, temp_db
):
    pipeline, _, docs_client, gmail_client = mock_pipeline_deps
    
    # Create fake returns
    mock_app.return_value.fetch.return_value = []
    mock_play.return_value.fetch.return_value = []
    mock_process.return_value = (10, 0, {})
    mock_window.return_value = ([], False)
    mock_assigner.return_value.assign_themes.return_value = []
    
    mock_note = MagicMock()
    mock_note.note_prose = "Test note"
    mock_note.title = "Test title"
    mock_gen.return_value = mock_note
    mock_render.return_value = "Rendered md"
    mock_email.return_value = ("Subject", "Intro")
    
    run_id = "run_test_1"
    iso_week = "2026-W28"
    
    # Simulate first run dying after cluster
    def mock_cluster_assign(*args, **kwargs):
        pipeline.storage.save_theme_set([])
        pipeline.run_manager.advance_stage(pipeline.run_manager.get_or_create_run(run_id, iso_week), "cluster")
        raise RuntimeError("Simulated crash")
        
    mock_assigner.return_value.assign_themes.side_effect = mock_cluster_assign
    
    with pytest.raises(RuntimeError):
        pipeline.run(run_id, iso_week)
        
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "cluster"
    assert chk.status == "failed"
    
    # Second run
    mock_assigner.return_value.assign_themes.side_effect = None
    mock_assigner.return_value.assign_themes.return_value = []
    
    # Reset mocks to ensure they aren't called again for stages before summarize
    mock_app.reset_mock()
    mock_play.reset_mock()
    mock_process.reset_mock()
    
    pipeline.run(run_id, iso_week)
    
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "done"
    assert chk.status == "completed"
    
    # Verify ingest wasn't re-run
    mock_app.return_value.fetch.assert_not_called()

@patch("app_review_insights.orchestrate.pipeline.get_windowed_reviews")
@patch("app_review_insights.orchestrate.pipeline.process_reviews")
@patch("app_review_insights.orchestrate.pipeline.generate_weekly_note")
@patch("app_review_insights.orchestrate.pipeline.render_markdown")
@patch("app_review_insights.orchestrate.pipeline.generate_email_content")
def test_resume_gmail_only(
    mock_email, mock_render, mock_gen, mock_process, mock_window, mock_pipeline_deps, temp_db
):
    pipeline, _, docs_client, gmail_client = mock_pipeline_deps
    run_id = "run_test_2"
    iso_week = "2026-W28"
    
    # Setup checkpoint past doc publish, but draft failed
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    pipeline.run_manager.advance_stage(chk, "publish_doc", output_pointer="doc_456")
    pipeline.idempotency.save_published_id("google_doc_id", iso_week, run_id, "doc_456")
    
    # Next stage is publish_email. We artificially fail it once.
    mock_email.return_value = ("Subj", "Intro")
    gmail_client.create_draft.side_effect = Exception("Network error")
    pipeline.run(run_id, iso_week)

    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "publish_email"
    assert chk.status == "failed"

    # Run again, draft succeeds
    gmail_client.create_draft.side_effect = None
    gmail_client.create_draft.return_value = "draft_456"

    # Reset mock so call_count is correct
    gmail_client.create_draft.reset_mock()
    docs_client.append_doc.reset_mock()

    pipeline.run(run_id, iso_week)

    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "done"
    assert chk.status == "completed"
    docs_client.append_doc.assert_not_called()
    gmail_client.create_draft.assert_called_once()
    
@patch("app_review_insights.orchestrate.pipeline.get_windowed_reviews")
@patch("app_review_insights.orchestrate.pipeline.process_reviews")
@patch("app_review_insights.orchestrate.pipeline.generate_weekly_note")
@patch("app_review_insights.orchestrate.pipeline.render_markdown")
@patch("app_review_insights.orchestrate.pipeline.generate_email_content")
def test_same_week_no_duplicate(
    mock_email, mock_render, mock_gen, mock_process, mock_window, mock_pipeline_deps, temp_db
):
    pipeline, _, docs_client, gmail_client = mock_pipeline_deps
    run_id = "run_test_3"
    iso_week = "2026-W28"
    
    mock_window.return_value = ([], False)
    mock_process.return_value = (10, 0, {})
    mock_note = MagicMock()
    mock_note.note_prose = "Test note"
    mock_note.title = "Test title"
    mock_gen.return_value = mock_note
    mock_render.return_value = "Rendered md"
    mock_email.return_value = ("Subj", "Intro")
    
    # Run 1
    pipeline.run(run_id, iso_week)
    docs_client.append_doc.assert_called_once()
    gmail_client.create_draft.assert_called_once()

    docs_client.reset_mock()
    gmail_client.reset_mock()

    # Run 2 (different run_id, same week)
    run_id_2 = "run_test_4"
    pipeline.run(run_id_2, iso_week)

    # Doc append is idempotent per week; the existing draft is updated, not recreated
    docs_client.append_doc.assert_not_called()
    gmail_client.create_draft.assert_not_called()
    gmail_client.update_draft.assert_called_once()
    
def test_iso_week_boundary():
    # Helper check
    dt = datetime(2026, 12, 31, tzinfo=timezone.utc) # Thursday
    year, week, _ = dt.isocalendar()
    assert year == 2026
    assert week == 53
    
@patch("app_review_insights.orchestrate.pipeline.PlayStoreSource")
@patch("app_review_insights.orchestrate.pipeline.AppStoreSource")
@patch("app_review_insights.orchestrate.pipeline.generate_weekly_note")
@patch("app_review_insights.orchestrate.pipeline.get_windowed_reviews")
@patch("app_review_insights.orchestrate.pipeline.process_reviews")
@patch("app_review_insights.orchestrate.pipeline.render_markdown")
def test_partial_source_annotation(
    mock_render, mock_process, mock_window, mock_gen, mock_app, mock_play, mock_pipeline_deps, temp_db
):
    pipeline, _, docs_client, gmail_client = mock_pipeline_deps
    run_id = "run_test_5"
    iso_week = "2026-W28"
    
    mock_app.return_value.fetch.return_value = []
    mock_play.return_value.fetch.side_effect = Exception("No play data")
    mock_process.return_value = (5, 0, {})
    mock_window.return_value = ([], False)
    
    mock_note = MagicMock()
    mock_note.note_prose = "Test note"
    mock_note.title = "Test title"
    mock_gen.return_value = mock_note
    mock_render.side_effect = lambda n, **_: n.note_prose
    
    pipeline.run(run_id, iso_week)
    
    artifact = temp_db.get_artifact(f"note_{run_id}")
    assert artifact is not None
    assert "*Note: Play Store data was unavailable for this run.*" in artifact.content

@patch("app_review_insights.orchestrate.pipeline.AppStoreSource")
def test_dry_run_no_side_effects(mock_app, mock_pipeline_deps, temp_db):
    pipeline, _, docs_client, gmail_client = mock_pipeline_deps
    run_id = "run_test_6"
    iso_week = "2026-W28"
    
    pipeline.run(run_id, iso_week, dry_run=True)
    
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "init"
    
    docs_client.create_doc.assert_not_called()
    gmail_client.create_draft.assert_not_called()

@patch("app_review_insights.orchestrate.pipeline.get_windowed_reviews")
@patch("app_review_insights.orchestrate.pipeline.generate_weekly_note")
def test_tpd_defer_checkpoint(mock_gen, mock_window, mock_pipeline_deps, temp_db):
    pipeline, _, docs_client, gmail_client = mock_pipeline_deps
    run_id = "run_test_7"
    iso_week = "2026-W28"
    
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    pipeline.run_manager.advance_stage(chk, "cluster", status="completed")
    
    mock_window.return_value = ([], False)
    mock_gen.side_effect = GroqBudgetExceeded("Exceeded")
    
    pipeline.run(run_id, iso_week)
    
    chk = pipeline.run_manager.get_or_create_run(run_id, iso_week)
    assert chk.stage == "summarize"
    assert chk.status == "deferred"
