class GroqBudgetExceeded(Exception):
    """Raised when the LLM usage exceeds the daily or absolute budget."""
    pass

class GroqUnavailable(Exception):
    """Raised when the Groq API is unavailable after bounded retries."""
    pass

class GroqMalformedResponse(Exception):
    """Raised when the Groq API returns a response that cannot be parsed as expected JSON, after retries."""
    pass
