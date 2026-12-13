"""Build the LLM client the config asks for (llm_provider: anthropic | groq)."""
from app_review_insights.storage.db import Storage

from .budget import TokenBudgetGuard, limits_for


def make_llm_client(config, storage: Storage):
    guard = TokenBudgetGuard(storage, limits_for(config.llm_provider))
    if config.llm_provider == "groq":
        from .groq_client import GroqClient
        return GroqClient(api_key=config.groq_api_key, budget_guard=guard, model=config.groq_model_name)
    from .anthropic_client import AnthropicClient
    return AnthropicClient(guard, model=config.anthropic_model_name, api_key=config.anthropic_api_key)
