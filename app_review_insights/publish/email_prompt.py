import logging
from typing import List, Tuple
from pydantic import BaseModel, Field

from app_review_insights.llm.groq_client import GroqClient
from app_review_insights.llm.errors import GroqUnavailable, GroqBudgetExceeded, GroqMalformedResponse
from app_review_insights.storage.models import ThemeRecord

logger = logging.getLogger(__name__)

class EmailDraft(BaseModel):
    subject: str = Field(description="Subject line for the email")
    intro: str = Field(description="2-3 sentence intro for the email")

def get_fallback_email(iso_week: str) -> Tuple[str, str]:
    return f"App Review Pulse — {iso_week}", "Here is the latest App Review Pulse."

def generate_email_content(
    groq_client: GroqClient, 
    iso_week: str, 
    themes: List[ThemeRecord]
) -> Tuple[str, str]:
    if not themes:
        return get_fallback_email(iso_week)
        
    theme_labels = [t.label for t in themes[:3]]
    
    system_prompt = (
        "You are an assistant drafting a short email intro for an app review report. "
        "Keep it to 2-3 sentences max. Respond in JSON."
    )
    
    user_prompt = (
        f"Draft a subject line and a short intro for the App Review Pulse for week {iso_week}. "
        f"The top themes this week are: {', '.join(theme_labels)}."
    )
    
    try:
        draft = groq_client.generate_structured(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=EmailDraft
        )
        return draft.subject, draft.intro
    except (GroqUnavailable, GroqBudgetExceeded, GroqMalformedResponse) as e:
        logger.warning(f"Failed to generate email via Groq, using fallback. Error: {e}")
        return get_fallback_email(iso_week)
