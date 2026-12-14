import pytest
import os
from app_review_insights.publish.gmail_mcp import GmailDraftCreator, GmailClient
from app_review_insights.publish.email_prompt import generate_email_content
from app_review_insights.publish.idempotency import IdempotencyManager
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ThemeRecord
from app_review_insights.llm.errors import GroqUnavailable

class FakeGmailClient(GmailClient):
    def __init__(self):
        self.drafts = {}
        self.create_count = 0
        self.update_count = 0
        self.deleted_drafts = set()

    def create_draft(self, subject: str, body: str, to: str) -> str:
        draft_id = f"draft_{self.create_count}"
        self.drafts[draft_id] = {"subject": subject, "body": body, "to": to}
        self.create_count += 1
        return draft_id

    def update_draft(self, draft_id: str, subject: str, body: str, to: str) -> None:
        if draft_id in self.deleted_drafts or draft_id not in self.drafts:
            raise RuntimeError("404 Not Found")
        
        self.drafts[draft_id] = {"subject": subject, "body": body, "to": to}
        self.update_count += 1

class MockFailingGroqClient:
    def generate_structured(self, *args, **kwargs):
        raise GroqUnavailable("Mocked failure")

@pytest.fixture
def storage():
    db_path = "test_publish_gmail.db"
    s = Storage(db_path=db_path)
    yield s
    if os.path.exists(db_path):
        os.remove(db_path)

@pytest.fixture
def fake_client():
    return FakeGmailClient()

@pytest.fixture
def idempotency_manager(storage):
    return IdempotencyManager(storage)

@pytest.fixture
def sample_themes():
    return [
        ThemeRecord(theme_id="1", run_id="r1", label="Onboarding", member_count=5, member_review_ids=[]),
        ThemeRecord(theme_id="2", run_id="r1", label="Payments", member_count=3, member_review_ids=[])
    ]

def test_draft_create_then_update(fake_client, idempotency_manager):
    creator = GmailDraftCreator(fake_client, idempotency_manager, default_recipient="test@example.com")
    iso_week = "2026-W28"
    run_id = "run_123"
    
    # 1st run - creates
    draft_id = creator.create_or_update_draft(
        iso_week=iso_week,
        run_id=run_id,
        subject="Pulse",
        intro="Hello",
        doc_url="http://doc"
    )
    assert fake_client.create_count == 1
    assert fake_client.update_count == 0
    assert draft_id is not None
    assert fake_client.drafts[draft_id]["subject"] == "Pulse"

    # 2nd run - updates
    creator.create_or_update_draft(
        iso_week=iso_week,
        run_id=run_id,
        subject="Pulse Updated",
        intro="Hello again",
        doc_url="http://doc"
    )
    assert fake_client.create_count == 1
    assert fake_client.update_count == 1
    assert fake_client.drafts[draft_id]["subject"] == "Pulse Updated"

def test_no_send_tool_present():
    # Assert GmailClient protocol does not have send_email or send
    assert not hasattr(GmailClient, "send_email"), "GmailClient should NOT have send_email capability"
    assert not hasattr(GmailClient, "send"), "GmailClient should NOT have send capability"
    
    file_path = os.path.join(os.path.dirname(__file__), "..", "app_review_insights", "publish", "gmail_mcp.py")
    with open(file_path, "r") as f:
        content = f.read()
    
    assert "send_email" not in content, "Should not expose send capability"
    assert "send(" not in content, "Should not expose send capability"

def test_groq_fail_fallback_subject(sample_themes):
    groq_client = MockFailingGroqClient()
    iso_week = "2026-W28"
    
    subject, intro = generate_email_content(groq_client, iso_week, sample_themes)
    
    assert subject == f"App Review Pulse — {iso_week}"
    assert intro == "Here is the latest App Review Pulse."

def test_missing_doc_url_defers(fake_client, idempotency_manager):
    creator = GmailDraftCreator(fake_client, idempotency_manager, default_recipient="test@example.com")
    iso_week = "2026-W28"
    run_id = "run_123"
    
    draft_id = creator.create_or_update_draft(
        iso_week=iso_week,
        run_id=run_id,
        subject="Pulse",
        intro="Hello",
        doc_url=None
    )
    
    # Should be skipped/deferred
    assert draft_id is None
    assert fake_client.create_count == 0

def test_recipient_default(fake_client, idempotency_manager):
    creator = GmailDraftCreator(fake_client, idempotency_manager, default_recipient="test@example.com")
    iso_week = "2026-W28"
    
    draft_id = creator.create_or_update_draft(
        iso_week=iso_week,
        run_id="run_123",
        subject="Pulse",
        intro="Hello",
        doc_url="http://doc"
    )
    
    assert fake_client.drafts[draft_id]["to"] == "test@example.com"


def test_render_and_email_link_the_dashboard_week():
    from app_review_insights.summarize.render import dashboard_week_url
    assert dashboard_week_url("https://x.streamlit.app/", "2026-W50") == "https://x.streamlit.app/?week=2026-W50"
    assert dashboard_week_url(None, "2026-W50") is None


def test_draft_id_is_read_from_the_server_reply():
    from app_review_insights.publish.mcp_http_client import draft_id_of
    assert draft_id_of('{\n  "draft_id": "r-398",\n  "message": "Draft created successfully."\n}') == "r-398"
    assert draft_id_of("r-398") == "r-398"
    assert draft_id_of('  r-398 \n') == "r-398"
