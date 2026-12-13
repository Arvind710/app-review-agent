import pytest
from app_review_insights.publish.docs_mcp import DocsPublisher, DocsClient
from app_review_insights.publish.idempotency import IdempotencyManager
from app_review_insights.summarize.models import WeeklyNote
from app_review_insights.storage.db import Storage
import os

DOC_ID = "doc_fixed_123"

class FakeDocsClient(DocsClient):
    """Fake for the current design: one configured doc, content prepended."""
    def __init__(self):
        self.appends = []  # (document_id, content)
        self.fail_next = False

    def append_doc(self, document_id: str, content: str) -> str:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("MCP unavailable")
        self.appends.append((document_id, content))
        return document_id

    def replace_section(self, document_id: str, heading: str, content: str) -> str:
        if not any(c.startswith(f"# {heading}") for _, c in self.appends):
            raise LookupError(f"Section not found: {heading}")
        self.replaced = getattr(self, "replaced", []) + [(heading, content)]
        return document_id

@pytest.fixture
def storage():
    db_path = "test_publish_docs.db"
    s = Storage(db_path=db_path)
    yield s
    if os.path.exists(db_path):
        os.remove(db_path)

@pytest.fixture
def fake_client():
    return FakeDocsClient()

@pytest.fixture
def idempotency_manager(storage):
    return IdempotencyManager(storage)

@pytest.fixture
def sample_note():
    return WeeklyNote(
        title="Weekly Note",
        iso_week="2026-W28",
        top_themes=["Theme 1"],
        quotes=["Quote 1"],
        actions=[],
        note_prose="Some prose",
        low_signal=False,
        run_id="run_123",
        generated_at="2026-07-10T12:00:00"
    )

def test_doc_append_once_per_week(fake_client, idempotency_manager, sample_note):
    """First publish appends; the same week is never appended twice."""
    publisher = DocsPublisher(fake_client, idempotency_manager, google_doc_id=DOC_ID)
    rendered_markdown = "# Weekly Note"

    doc_id = publisher.publish(sample_note, rendered_markdown)
    assert doc_id == DOC_ID
    assert len(fake_client.appends) == 1
    assert fake_client.appends[0][0] == DOC_ID
    content = fake_client.appends[0][1]
    assert content.startswith("# Weekly Note")
    assert content.rstrip().endswith("---")  # divider from the previous week
    assert "=====" not in content and "Generated at" not in content  # footer comes from the renderer only

    # 2nd publish for the same week is idempotent — no new append
    doc_id_2 = publisher.publish(sample_note, rendered_markdown + "\nUpdated")
    assert doc_id_2 == DOC_ID
    assert len(fake_client.appends) == 1

def test_doc_no_id_skips(fake_client, idempotency_manager, sample_note):
    """Without a configured doc id, publishing is skipped (returns None)."""
    publisher = DocsPublisher(fake_client, idempotency_manager, google_doc_id="")
    assert publisher.publish(sample_note, "# Weekly Note") is None
    assert fake_client.appends == []

def test_docs_unavailable_nonfatal(fake_client, idempotency_manager, sample_note):
    publisher = DocsPublisher(fake_client, idempotency_manager, google_doc_id=DOC_ID)

    fake_client.fail_next = True
    with pytest.raises(RuntimeError, match="MCP unavailable"):
        publisher.publish(sample_note, "# Weekly Note")

    # Failure was not recorded as published: next attempt appends normally
    doc_id = publisher.publish(sample_note, "# Weekly Note")
    assert doc_id == DOC_ID
    assert len(fake_client.appends) == 1

def test_no_google_rest():
    # Inspect the source file for googleapiclient or requests imports
    file_path = os.path.join(os.path.dirname(__file__), "..", "app_review_insights", "publish", "docs_mcp.py")
    with open(file_path, "r") as f:
        content = f.read()

    assert "googleapiclient" not in content, "Should not use Google REST API"
    assert "requests" not in content, "Should not use raw requests to Google"
    assert "oauth" not in content.lower(), "Should not handle OAuth directly"


def test_rerun_of_a_week_replaces_its_entry(fake_client, idempotency_manager, sample_note):
    """A later run of the same week updates that week's entry, never adds a second."""
    publisher = DocsPublisher(fake_client, idempotency_manager, google_doc_id=DOC_ID)
    publisher.publish(sample_note, "# Weekly Note\nold")
    rerun = sample_note.model_copy(update={"run_id": "run_456"})
    publisher.publish(rerun, "# Weekly Note\nnew")
    assert len(fake_client.appends) == 1
    assert fake_client.replaced == [("Weekly Note", "# Weekly Note\nnew\n\n---\n")]
    # The re-run now owns the entry: retrying it is a no-op
    publisher.publish(rerun, "# Weekly Note\nnew")
    assert len(fake_client.replaced) == 1


def test_rerun_adds_entry_if_it_was_removed(fake_client, idempotency_manager, sample_note):
    publisher = DocsPublisher(fake_client, idempotency_manager, google_doc_id=DOC_ID)
    publisher.publish(sample_note, "# Something else")
    publisher.publish(sample_note.model_copy(update={"run_id": "run_456"}), "# Weekly Note\nnew")
    assert len(fake_client.appends) == 2
