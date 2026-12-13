import os
from dataclasses import dataclass
import time
from datetime import datetime, timezone
import logging

from app_review_insights.storage.db import Storage
from .errors import GroqBudgetExceeded

logger = logging.getLogger(__name__)



@dataclass(frozen=True)
class Limits:
    tpm: int
    tpd: int
    rpm: int
    rpd: int

    # Headroom to avoid hitting exact limits
    @property
    def budget_tpm(self) -> int:
        return int(self.tpm * 0.875)

    @property
    def budget_tpd(self) -> int:
        return int(self.tpd * 0.9)

    @property
    def budget_rpm(self) -> int:
        return max(self.rpm - 2, 1)

    @property
    def budget_rpd(self) -> int:
        return int(self.rpd * 0.9)


def _env(names, default: int) -> int:
    for n in names:
        if os.getenv(n):
            return int(os.environ[n])
    return default


def limits_for(provider: str = "groq") -> Limits:
    """Per-provider limits, each overridable from the environment.

    groq: the free plan for openai/gpt-oss-120b as shown on the console Limits
    page (2026-12-13): 30 RPM, 1K RPD, 8K TPM, 200K TPD (GROQ_MAX_*).
    anthropic: no free plan, so the day limit is a spending guard (~2M tokens
    a day, a few dollars on Sonnet); minute limits sit under a new account's
    rate limits, and the SDK retries any 429 (LLM_MAX_*)."""
    if provider == "anthropic":
        keys = lambda k: [f"LLM_MAX_{k}"]  # noqa: E731
        return Limits(_env(keys("TPM"), 40_000), _env(keys("TPD"), 2_000_000),
                      _env(keys("RPM"), 45), _env(keys("RPD"), 20_000))
    keys = lambda k: [f"LLM_MAX_{k}", f"GROQ_MAX_{k}"]  # noqa: E731
    return Limits(_env(keys("TPM"), 8000), _env(keys("TPD"), 200000),
                  _env(keys("RPM"), 30), _env(keys("RPD"), 1000))


_GROQ = limits_for("groq")
MAX_TPM, MAX_TPD, MAX_RPM, MAX_RPD = _GROQ.tpm, _GROQ.tpd, _GROQ.rpm, _GROQ.rpd
BUDGET_TPM_LIMIT, BUDGET_TPD_LIMIT = _GROQ.budget_tpm, _GROQ.budget_tpd
BUDGET_RPM_LIMIT, BUDGET_RPD_LIMIT = _GROQ.budget_rpm, _GROQ.budget_rpd

class TokenBudgetGuard:
    def __init__(self, storage: Storage, limits: Limits = None):
        self.storage = storage
        self.limits = limits or limits_for("groq")

    def _get_minute_bucket(self) -> str:
        """Returns the current minute in 'YYYY-MM-DDTHH:MM' format."""
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")

    def _get_day_bucket(self) -> str:
        """Returns the current day in 'YYYY-MM-DD' format."""
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def wait_if_needed(self, estimated_tokens: int):
        """
        Check if the estimated tokens will exceed the current minute or day budget.
        Sleeps until the next minute if the minute budget is exceeded.
        Raises GroqBudgetExceeded if the day budget is exceeded.
        """
        if estimated_tokens > self.limits.budget_tpm:
            logger.warning(f"Estimated tokens {estimated_tokens} exceeds TPM budget limit {self.limits.budget_tpm}")
            if estimated_tokens > self.limits.tpm:
                raise GroqBudgetExceeded(f"Call size {estimated_tokens} tokens exceeds hard TPM limit {self.limits.tpm}.")

        # Check day limits
        day_bucket = self._get_day_bucket()
        day_tokens, day_requests = self.storage.get_usage_since("day_bucket", day_bucket)
        
        if day_tokens + estimated_tokens > self.limits.budget_tpd:
            raise GroqBudgetExceeded(f"Daily token limit reached: {day_tokens} + {estimated_tokens} > {self.limits.budget_tpd}")
        
        if day_requests + 1 > self.limits.budget_rpd:
            raise GroqBudgetExceeded(f"Daily request limit reached: {day_requests} + 1 > {self.limits.budget_rpd}")

        # Check minute limits and sleep if necessary
        while True:
            minute_bucket = self._get_minute_bucket()
            minute_tokens, minute_requests = self.storage.get_usage_since("minute_bucket", minute_bucket)
            
            if minute_tokens + estimated_tokens > self.limits.budget_tpm or minute_requests + 1 > self.limits.budget_rpm:
                now = datetime.now(timezone.utc)
                seconds_to_wait = 60 - now.second
                logger.info(f"Rate limit approaching (minute tokens: {minute_tokens}, requests: {minute_requests}). Waiting {seconds_to_wait}s for next minute.")
                time.sleep(seconds_to_wait + 0.1)
                continue
            
            break

    def record_usage(self, tokens_used: int):
        """Record the actual tokens used for a request."""
        minute_bucket = self._get_minute_bucket()
        day_bucket = self._get_day_bucket()
        self.storage.log_usage(minute_bucket, day_bucket, tokens_used, request_count=1)
