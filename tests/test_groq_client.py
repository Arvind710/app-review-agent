import pytest
import responses
from unittest.mock import patch
from pydantic import BaseModel

from app_review_insights.storage.db import Storage
from app_review_insights.llm.budget import TokenBudgetGuard
from app_review_insights.llm.groq_client import GroqClient
from app_review_insights.llm.errors import GroqMalformedResponse

class DummyResponse(BaseModel):
    summary: str

@pytest.fixture
def temp_storage(tmp_path):
    db_path = tmp_path / "test_groq_client.db"
    return Storage(str(db_path))

@pytest.fixture
def budget_guard(temp_storage):
    return TokenBudgetGuard(temp_storage)

def test_missing_key_failfast(budget_guard):
    with pytest.raises(ValueError, match="Groq API key is required"):
        GroqClient("", budget_guard)
    
    with pytest.raises(ValueError, match="Groq API key is required"):
        GroqClient(None, budget_guard)

@responses.activate
def test_429_retry_after(budget_guard):
    client = GroqClient("fake-key", budget_guard)
    
    # First request returns 429 with Retry-After
    responses.add(
        responses.POST,
        "https://api.groq.com/openai/v1/chat/completions",
        status=429,
        headers={"Retry-After": "1"}
    )
    
    # Second request succeeds
    responses.add(
        responses.POST,
        "https://api.groq.com/openai/v1/chat/completions",
        json={
            "choices": [{"message": {"content": '{"summary": "success"}'}}],
            "usage": {"total_tokens": 100}
        },
        status=200
    )
    
    with patch('time.sleep') as mock_sleep, \
         patch.object(budget_guard, 'wait_if_needed'):
        
        result = client.generate_structured("system", "user", DummyResponse)
        
        assert result.summary == "success"
        mock_sleep.assert_called_once_with(1)

@responses.activate
def test_estimate_selfcorrect(budget_guard):
    client = GroqClient("fake-key", budget_guard)
    
    responses.add(
        responses.POST,
        "https://api.groq.com/openai/v1/chat/completions",
        json={
            "choices": [{"message": {"content": '{"summary": "test"}'}}],
            "usage": {"total_tokens": 500} # Actual is 500
        },
        status=200
    )
    
    with patch.object(budget_guard, 'wait_if_needed'), \
         patch.object(budget_guard, 'record_usage') as mock_record:
        
        # System prompt + user prompt is very short, estimate will be low.
        client.generate_structured("sys", "usr", DummyResponse)
        
        # It should record the actual tokens (500) from the API response
        mock_record.assert_called_once_with(500)

@responses.activate
def test_malformed_json_retry(budget_guard):
    client = GroqClient("fake-key", budget_guard)
    
    # First response is malformed JSON
    responses.add(
        responses.POST,
        "https://api.groq.com/openai/v1/chat/completions",
        json={
            "choices": [{"message": {"content": '{"summary": "missing quote}'}}],
            "usage": {"total_tokens": 100}
        },
        status=200
    )
    
    # Second response is good
    responses.add(
        responses.POST,
        "https://api.groq.com/openai/v1/chat/completions",
        json={
            "choices": [{"message": {"content": '{"summary": "fixed quote"}'}}],
            "usage": {"total_tokens": 150}
        },
        status=200
    )
    
    with patch.object(budget_guard, 'wait_if_needed'), \
         patch.object(budget_guard, 'record_usage'):
        
        result = client.generate_structured("sys", "usr", DummyResponse)
        assert result.summary == "fixed quote"
        assert len(responses.calls) == 2

@responses.activate
def test_malformed_json_fails_after_retry(budget_guard):
    client = GroqClient("fake-key", budget_guard)
    
    # First response is malformed
    responses.add(
        responses.POST,
        "https://api.groq.com/openai/v1/chat/completions",
        json={"choices": [{"message": {"content": 'bad'}}], "usage": {}},
        status=200
    )
    
    # Second response is also malformed
    responses.add(
        responses.POST,
        "https://api.groq.com/openai/v1/chat/completions",
        json={"choices": [{"message": {"content": 'still bad'}}], "usage": {}},
        status=200
    )
    
    with patch.object(budget_guard, 'wait_if_needed'):
        with pytest.raises(GroqMalformedResponse):
            client.generate_structured("sys", "usr", DummyResponse)
