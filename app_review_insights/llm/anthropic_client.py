"""Claude (Anthropic API) client with the same interface as GroqClient.

Every LLM step (residual labelling, new theme names, pain points, the weekly
note, the email) calls generate_structured(system, user, Model). Here the reply
is constrained to the Pydantic schema by the API's structured outputs, so it
always parses; there is no "fix your JSON" retry.
"""
import logging
from typing import Optional, Type, TypeVar

import anthropic
from pydantic import BaseModel

from .budget import TokenBudgetGuard
from .errors import GroqMalformedResponse, GroqUnavailable
from .estimator import estimate_tokens

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "claude-sonnet-5-5"
# A declined request is re-run server-side on Anthropic's recommended fallback model
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicClient:
    def __init__(self, budget_guard: TokenBudgetGuard, model: str = DEFAULT_MODEL,
                 api_key: Optional[str] = None, effort: str = "low"):
        self.budget_guard = budget_guard
        self.model = model
        # Labelling and short summaries need little deliberation; low effort keeps calls quick and cheap
        self.effort = effort
        # No key given: the SDK finds ANTHROPIC_API_KEY or an `ant auth login` profile
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=5) if api_key \
            else anthropic.Anthropic(max_retries=5)

    def generate_structured(self, system_prompt: str, user_prompt: str, response_model: Type[T],
                            temperature: float = 0.1) -> T:
        """`temperature` is accepted for interface compatibility and not sent:
        current Claude models reject non-default sampling parameters."""
        estimated = estimate_tokens(system_prompt + "\n" + user_prompt) + 400
        self.budget_guard.wait_if_needed(estimated)
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=16000,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                output_format=response_model,
                output_config={"effort": self.effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            raise ValueError(f"Anthropic API: not authenticated. Set ANTHROPIC_API_KEY or run `ant auth login`. {e}") from e
        except (anthropic.RateLimitError, anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            raise GroqUnavailable(f"Anthropic API unavailable: {e}") from e

        usage = response.usage
        self.budget_guard.record_usage((usage.input_tokens or 0) + (usage.output_tokens or 0))

        if response.stop_reason == "refusal":
            raise GroqMalformedResponse(f"Request declined (stop_details={response.stop_details})")
        if response.stop_reason == "max_tokens":
            raise GroqMalformedResponse("Response cut off at max_tokens")
        parsed = response.parsed_output
        if parsed is None:
            raise GroqMalformedResponse("No structured output in the response")
        return parsed
