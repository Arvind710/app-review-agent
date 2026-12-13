import os
import time
from datetime import datetime, timezone
import logging

from app_review_insights.storage.db import Storage
from .errors import GroqBudgetExceeded

logger = logging.getLogger(__name__)

# Groq limits for openai/gpt-oss-120b. Defaults are the free plan, as shown on
# the account's console Limits page (2026-12-13): 30 RPM, 1K RPD, 8K TPM, 200K TPD.
# On a paid tier, set GROQ_MAX_TPM / GROQ_MAX_TPD / GROQ_MAX_RPM / GROQ_MAX_RPD to
# the values on that page; the guard keeps ~10% headroom below each.
MAX_TPM = int(os.getenv("GROQ_MAX_TPM") or 8000)
MAX_TPD = int(os.getenv("GROQ_MAX_TPD") or 200000)
MAX_RPM = int(os.getenv("GROQ_MAX_RPM") or 30)
MAX_RPD = int(os.getenv("GROQ_MAX_RPD") or 1000)

# Headroom to avoid hitting exact limits
BUDGET_TPM_LIMIT = int(MAX_TPM * 0.875)
BUDGET_TPD_LIMIT = int(MAX_TPD * 0.9)
BUDGET_RPM_LIMIT = max(MAX_RPM - 2, 1)
BUDGET_RPD_LIMIT = int(MAX_RPD * 0.9)

class TokenBudgetGuard:
    def __init__(self, storage: Storage):
        self.storage = storage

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
        if estimated_tokens > BUDGET_TPM_LIMIT:
            logger.warning(f"Estimated tokens {estimated_tokens} exceeds TPM budget limit {BUDGET_TPM_LIMIT}")
            if estimated_tokens > MAX_TPM:
                raise GroqBudgetExceeded(f"Call size {estimated_tokens} tokens exceeds hard TPM limit {MAX_TPM}.")

        # Check day limits
        day_bucket = self._get_day_bucket()
        day_tokens, day_requests = self.storage.get_usage_since("day_bucket", day_bucket)
        
        if day_tokens + estimated_tokens > BUDGET_TPD_LIMIT:
            raise GroqBudgetExceeded(f"Daily token limit reached: {day_tokens} + {estimated_tokens} > {BUDGET_TPD_LIMIT}")
        
        if day_requests + 1 > BUDGET_RPD_LIMIT:
            raise GroqBudgetExceeded(f"Daily request limit reached: {day_requests} + 1 > {BUDGET_RPD_LIMIT}")

        # Check minute limits and sleep if necessary
        while True:
            minute_bucket = self._get_minute_bucket()
            minute_tokens, minute_requests = self.storage.get_usage_since("minute_bucket", minute_bucket)
            
            if minute_tokens + estimated_tokens > BUDGET_TPM_LIMIT or minute_requests + 1 > BUDGET_RPM_LIMIT:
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
