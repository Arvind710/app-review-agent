"""Claude client: same interface as GroqClient, schema-constrained output, budget recorded."""
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from app_review_insights.llm import anthropic_client as ac
from app_review_insights.llm.budget import limits_for
from app_review_insights.llm.errors import GroqBudgetExceeded, GroqMalformedResponse


class Out(BaseModel):
    label: str


class _Guard:
    def __init__(self, fail=False):
        self.recorded, self.fail = [], fail

    def wait_if_needed(self, n):
        if self.fail:
            raise GroqBudgetExceeded("day limit")

    def record_usage(self, n):
        self.recorded.append(n)


def _client(monkeypatch, response, guard=None):
    calls = []

    class _Messages:
        def parse(self, **kw):
            calls.append(kw)
            return response

    fake = SimpleNamespace(beta=SimpleNamespace(messages=_Messages()))
    monkeypatch.setattr(ac.anthropic, "Anthropic", lambda **kw: fake)
    return ac.AnthropicClient(guard or _Guard(), api_key="k"), calls


def _resp(parsed=None, stop="end_turn"):
    return SimpleNamespace(parsed_output=parsed, stop_reason=stop, stop_details=None,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20))


def test_returns_parsed_model_and_records_usage(monkeypatch):
    guard = _Guard()
    client, calls = _client(monkeypatch, _resp(Out(label="Trading")), guard)
    assert client.generate_structured("sys", "user", Out) == Out(label="Trading")
    assert guard.recorded == [120]
    kw = calls[0]
    assert kw["model"] == "claude-sonnet-5-5" and kw["output_format"] is Out
    assert kw["fallbacks"] == "default" and "temperature" not in kw


def test_refusal_and_cutoff_raise(monkeypatch):
    for stop in ("refusal", "max_tokens"):
        client, _ = _client(monkeypatch, _resp(None, stop))
        with pytest.raises(GroqMalformedResponse):
            client.generate_structured("s", "u", Out)


def test_budget_stop_propagates(monkeypatch):
    client, calls = _client(monkeypatch, _resp(Out(label="x")), _Guard(fail=True))
    with pytest.raises(GroqBudgetExceeded):
        client.generate_structured("s", "u", Out)
    assert calls == []


def test_provider_limits(monkeypatch):
    monkeypatch.delenv("LLM_MAX_TPD", raising=False)
    assert limits_for("groq").tpd == 200000
    assert limits_for("anthropic").tpd == 2_000_000
    monkeypatch.setenv("LLM_MAX_TPD", "500000")
    assert limits_for("anthropic").budget_tpd == 450000
