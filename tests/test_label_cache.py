"""Each review is labelled by the LLM once; a budget stop defers instead of degrading the week."""
import pytest

from app_review_insights.cluster.reconcile import BatchClassification, classify_reviews
from app_review_insights.llm.errors import GroqBudgetExceeded
from app_review_insights.storage.db import Storage


class _Groq:
    def __init__(self, fail_after=None):
        self.calls, self.fail_after = 0, fail_after

    def generate_structured(self, system, user, model):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise GroqBudgetExceeded("Daily token limit reached")
        idx = [int(line.split(":")[0]) for line in user.splitlines()]
        return BatchClassification(assignments=[{"index": i, "label": "Trading"} for i in idx])


def test_labels_saved_per_batch_and_budget_stop_raises():
    saved = {}
    groq = _Groq(fail_after=1)
    with pytest.raises(GroqBudgetExceeded):
        classify_reviews({i: f"review {i}" for i in range(20)}, ["Trading"], groq,
                         batch_size=12, on_batch=saved.update)
    assert sorted(saved) == list(range(12))  # the first, paid-for batch is kept


def test_review_label_store_roundtrip(tmp_path):
    db = Storage(str(tmp_path / "l.db"))
    db.save_review_labels({"a": "Trading", "b": "KYC"}, "claude-sonnet-5-5")
    db.save_review_labels({"a": "Customer Support"}, "claude-sonnet-5-5")
    db.save_review_labels({"c": "Trading"}, "openai/gpt-oss-120b")
    assert db.get_review_labels(["a", "b", "c"], "claude-sonnet-5-5") == {"a": "Customer Support", "b": "KYC"}
    assert db.get_review_labels(["a", "b", "c"], "openai/gpt-oss-120b") == {"c": "Trading"}
