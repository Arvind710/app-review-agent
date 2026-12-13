import time
import json
import logging
from typing import Type, TypeVar
import requests
from pydantic import BaseModel, ValidationError

from .errors import GroqUnavailable, GroqMalformedResponse
from .budget import TokenBudgetGuard
from .estimator import estimate_tokens

logger = logging.getLogger(__name__)

T = TypeVar('T', bound=BaseModel)

class GroqClient:
    def __init__(self, api_key: str, budget_guard: TokenBudgetGuard, model: str = "openai/gpt-oss-120b"):
        if not api_key:
            raise ValueError("Groq API key is required.")
        self.api_key = api_key
        self.budget_guard = budget_guard
        self.base_url = "https://api.groq.com/openai/v1/chat/completions"
        self.model = model

    def _model_options(self) -> dict:
        """Reasoning models (gpt-oss) need little reasoning for labelling and
        summarising; low effort keeps calls fast and inside the TPM budget."""
        return {"reasoning_effort": "low"} if self.model.startswith("openai/gpt-oss") else {}

    def _execute_request(self, payload: dict) -> requests.Response:
        """Execute the HTTP request with retry logic for 429 and transient errors."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        
        max_retries = 3
        base_backoff = 2
        
        for attempt in range(max_retries):
            try:
                response = requests.post(self.base_url, headers=headers, json=payload, timeout=30)
                
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        wait_time = int(retry_after)
                    else:
                        wait_time = base_backoff ** attempt
                        
                    logger.warning(f"Groq API 429 Rate Limit. Waiting {wait_time} seconds before retry.")
                    time.sleep(wait_time)
                    continue
                    
                response.raise_for_status()
                return response
                
            except requests.exceptions.RequestException as e:
                # If it's a 4xx error (other than 429), don't retry, it's likely a bad request
                if isinstance(e, requests.exceptions.HTTPError) and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                    if e.response.status_code == 401:
                        raise ValueError(f"Groq API Error: Unauthorized. Check API key. {e}") from e
                    raise GroqUnavailable(f"Groq API Error: {e}") from e
                    
                if attempt == max_retries - 1:
                    raise GroqUnavailable(f"Groq API unavailable after {max_retries} attempts: {e}") from e
                    
                wait_time = base_backoff ** attempt
                logger.warning(f"Groq API transient error: {e}. Retrying in {wait_time}s.")
                time.sleep(wait_time)
                
        raise GroqUnavailable("Failed to get a response from Groq API")

    def generate_structured(
        self, 
        system_prompt: str, 
        user_prompt: str, 
        response_model: Type[T],
        temperature: float = 0.1
    ) -> T:
        """
        Generate a structured response parsed into the given Pydantic model.
        """
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            **self._model_options(),
        }

        # Estimate tokens
        prompt_text = system_prompt + "\n" + user_prompt
        estimated_tokens = estimate_tokens(prompt_text) + 200 # +200 is a safe padding for completion
        
        # Wait if budget dictates
        self.budget_guard.wait_if_needed(estimated_tokens)
        
        # Execute first attempt
        response = self._execute_request(payload)
        data = response.json()
        
        # Record actual usage
        usage = data.get("usage", {})
        total_tokens = usage.get("total_tokens", estimated_tokens)
        self.budget_guard.record_usage(total_tokens)
        
        content = data["choices"][0]["message"]["content"]
        
        # Try to parse
        try:
            parsed_json = json.loads(content)
            return response_model.model_validate(parsed_json)
        except (json.JSONDecodeError, ValidationError) as e:
            logger.warning(f"Failed to parse initial LLM response as valid JSON schema: {e}. Retrying once.")
            
            # Retry once with a "fix your JSON" message
            fix_prompt = f"Your previous response was malformed. Please return a valid JSON object matching the requested schema. Error: {str(e)}"
            
            retry_payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": fix_prompt}
                ],
                "temperature": temperature,
                "response_format": {"type": "json_object"},
                **self._model_options(),
            }
            
            # Re-estimate for retry call
            retry_estimated_tokens = estimate_tokens(system_prompt + user_prompt + content + fix_prompt) + 200
            self.budget_guard.wait_if_needed(retry_estimated_tokens)
            
            retry_response = self._execute_request(retry_payload)
            retry_data = retry_response.json()
            
            retry_usage = retry_data.get("usage", {})
            retry_total_tokens = retry_usage.get("total_tokens", retry_estimated_tokens)
            self.budget_guard.record_usage(retry_total_tokens)
            
            retry_content = retry_data["choices"][0]["message"]["content"]
            
            try:
                retry_parsed_json = json.loads(retry_content)
                return response_model.model_validate(retry_parsed_json)
            except (json.JSONDecodeError, ValidationError) as final_e:
                raise GroqMalformedResponse(f"Failed to parse response after retry: {final_e}\nContent: {retry_content}") from final_e
