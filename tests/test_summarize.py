import pytest
from typing import Type
from pydantic import BaseModel

from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ReviewRecord, ThemeRecord
from app_review_insights.summarize.models import LLMNoteResponse, GeneratedAction
from app_review_insights.summarize.select import rank_top_themes, extract_quotes, validate_quote_substring
from app_review_insights.summarize.generate import generate_weekly_note, truncate_to_word_count
from app_review_insights.summarize.render import render_markdown

class MockGroqClient:
    def __init__(self):
        self.response_to_return = LLMNoteResponse(
            note_prose="This is a test note.",
            actions=[
                GeneratedAction(action="Fix bug A", theme_label="Bugs"),
                GeneratedAction(action="Improve UI", theme_label="UI"),
                GeneratedAction(action="Add feature X", theme_label="Features")
            ]
        )
        self.last_system_prompt = ""
        self.last_user_prompt = ""

    def generate_structured(self, system_prompt: str, user_prompt: str, response_model: Type[BaseModel], temperature: float = 0.1):
        self.last_system_prompt = system_prompt
        self.last_user_prompt = user_prompt
        return self.response_to_return

@pytest.fixture
def storage(tmp_path):
    db_file = tmp_path / "test.db"
    db = Storage(str(db_file))
    # Initialize some dummy data
    db.upsert_review(ReviewRecord(review_id="r1", source="test", original_id="1", title="Title1", text="This is a very long review that talks about bugs. " * 20, rating=1, review_date="2023-01-01", app_version="1", storefront="us", locale="en"))
    db.upsert_review(ReviewRecord(review_id="r2", source="test", original_id="2", title="Title2", text="Love the UI.", rating=5, review_date="2023-01-02", app_version="1", storefront="us", locale="en"))
    db.upsert_review(ReviewRecord(review_id="r3", source="test", original_id="3", title="Title3", text="Need more features.", rating=3, review_date="2023-01-03", app_version="1", storefront="us", locale="en"))
    return db

@pytest.fixture
def themes():
    return [
        ThemeRecord(theme_id="t1", run_id="run1", label="Bugs", member_count=10, member_review_ids=["r1"]),
        ThemeRecord(theme_id="t2", run_id="run1", label="UI", member_count=8, member_review_ids=["r2"]),
        ThemeRecord(theme_id="t3", run_id="run1", label="Features", member_count=5, member_review_ids=["r3"]),
        ThemeRecord(theme_id="t4", run_id="run1", label="Support", member_count=2, member_review_ids=[]),
        ThemeRecord(theme_id="t5", run_id="run1", label="Pricing", member_count=1, member_review_ids=[])
    ]

def test_top3_deterministic(themes):
    top = rank_top_themes(themes)
    assert len(top) == 3
    assert [t.label for t in top] == ["Bugs", "UI", "Features"]

def test_quotes_substring(themes, storage):
    top = rank_top_themes(themes)
    quotes = extract_quotes(top, storage, max_length=500)
    assert len(quotes) == 3
    assert "Love the UI." in quotes
    # Verify validation
    for q in quotes:
        assert validate_quote_substring(q, ["Love the UI.", "This is a very long review that talks about bugs. " * 20, "Need more features."])

def test_quote_shortfall(storage):
    # Only 2 themes have members
    th = [
        ThemeRecord(theme_id="t1", run_id="run1", label="Bugs", member_count=10, member_review_ids=["r1"]),
        ThemeRecord(theme_id="t2", run_id="run1", label="Support", member_count=2, member_review_ids=[])
    ]
    quotes = extract_quotes(th, storage)
    assert len(quotes) == 1

def test_quote_trim_revalidate(themes, storage):
    top = rank_top_themes(themes)
    # The review r1 is very long. Trim to 50
    quotes = extract_quotes(top, storage, max_length=50)
    long_quote = quotes[0]
    assert len(long_quote) <= 53 # 50 + "..."
    assert long_quote.endswith("...")
    assert validate_quote_substring(long_quote, ["This is a very long review that talks about bugs. " * 20])

def test_quote_reject_fabricated():
    # If LLM generated a fake quote, validate_quote_substring returns False
    assert not validate_quote_substring("This is a fabricated quote", ["Love the UI.", "Need more features."])

def test_wordcount_gate():
    long_text = "word " * 300
    truncated = truncate_to_word_count(long_text, 250)
    words = truncated.split()
    assert len(words) <= 250
    assert truncated.endswith("...")

def test_wordcount_trim_fallback(themes, storage):
    client = MockGroqClient()
    # Mock LLM returning > 250 words
    client.response_to_return.note_prose = "word " * 300
    note = generate_weekly_note("run1", "2023-W01", themes, storage, client)
    assert len(note.note_prose.split()) <= 250
    assert note.note_prose.endswith("...")

def test_actions_count_and_tag(themes, storage):
    client = MockGroqClient()
    # Hallucinated theme label
    client.response_to_return.actions[0].theme_label = "Hallucinated"
    note = generate_weekly_note("run1", "2023-W01", themes, storage, client)
    assert len(note.actions) == 3
    # The hallucinated label should be replaced by the first valid label (Bugs)
    for act in note.actions:
        assert act.theme_label in ["Bugs", "UI", "Features"]
    assert note.actions[0].theme_label == "Bugs"

def test_snippets_scrubbed_truncated(themes, storage):
    client = MockGroqClient()
    generate_weekly_note("run1", "2023-W01", themes, storage, client)
    user_prompt = client.last_user_prompt
    assert "Bugs" in user_prompt
    assert "UI" in user_prompt
    # Evidence snippet should be truncated
    # Max words is 20, so "This is a very long review..." should be truncated
    assert "..." in user_prompt

def test_low_signal_propagates(themes, storage):
    client = MockGroqClient()
    note = generate_weekly_note("run1", "2023-W01", themes, storage, client, low_signal=True)
    assert note.low_signal is True
    md = render_markdown(note)
    assert "Low review volume this period." in md

def test_both_sources_empty(storage):
    client = MockGroqClient()
    note = generate_weekly_note("run1", "2023-W01", [], storage, client)
    assert note.top_themes == []
    assert note.quotes == []
    assert note.actions == []
    assert note.low_signal is True
    assert note.note_prose == "No reviews available for this week."
