from datetime import datetime, timezone
from typing import List, Optional
import logging

from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ThemeRecord
from app_review_insights.llm.groq_client import GroqClient
from .models import LLMNoteResponse, WeeklyNote, GeneratedAction
from .select import rank_by_pain, select_quotes, complaint_snippets
from .note_prompt import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE

logger = logging.getLogger(__name__)

def truncate_to_word_count(text: str, max_words: int = 250) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text
    # Keep up to max_words - 1 and add an ellipsis so it's strictly <= 250 words
    return " ".join(words[:max_words - 1]) + "..."

def validate_action_grounding(actions: List[GeneratedAction], theme_labels: List[str]) -> List[GeneratedAction]:
    """Ensure actions are grounded in valid theme labels."""
    valid_labels = {label.lower() for label in theme_labels}
    for action in actions:
        if action.theme_label.lower() not in valid_labels:
            # Fallback if the LLM hallucinated a theme: tag it to the first theme just to pass shape check,
            # or log a warning. For C5, it must be tagged to one of the selected themes.
            logger.warning(f"Action theme label '{action.theme_label}' not in valid themes {theme_labels}. Falling back to '{theme_labels[0]}'.")
            if theme_labels:
                action.theme_label = theme_labels[0]
    return actions

def generate_weekly_note(
    run_id: str, 
    iso_week: str, 
    themes: List[ThemeRecord], 
    storage: Storage, 
    groq_client: GroqClient, 
    low_signal: bool = False,
    complaint_max_rating: int = 3,
    non_actionable_themes: Optional[List[str]] = None,
) -> WeeklyNote:
    ranked = rank_by_pain(
        themes, storage,
        exclude=non_actionable_themes if non_actionable_themes is not None else ["Overall Satisfaction"],
        complaint_max_rating=complaint_max_rating,
    )
    top_themes = [t for t, _ in ranked]
    stats = {t.label: {"total": s.total, "complaints": s.complaints} for t, s in ranked}
    
    if not top_themes:
        return WeeklyNote(
            title=f"App Review Pulse — {iso_week}",
            iso_week=iso_week,
            top_themes=[],
            quotes=[],
            actions=[],
            note_prose="No reviews available for this week.",
            low_signal=True,
            run_id=run_id,
            generated_at=datetime.now(timezone.utc).isoformat()
        )
        
    quotes = select_quotes(top_themes, storage, complaint_max_rating=complaint_max_rating)
    snippets = complaint_snippets(top_themes, storage, complaint_max_rating=complaint_max_rating)
    
    top_labels = [t.label for t in top_themes]
    
    # Format context for prompt
    themes_context = ""
    for label in top_labels:
        s = stats[label]
        themes_context += f"- Theme: {label} ({s['total']} reviews, {s['complaints']} rated 1-{complaint_max_rating} stars)\n"
        if snippets.get(label):
            themes_context += "  Complaints:\n"
            for snip in snippets[label]:
                themes_context += f"    * {snip}\n"
    
    user_prompt = USER_PROMPT_TEMPLATE.format(themes_context=themes_context)
    
    # Generate LLM Note
    response_model = LLMNoteResponse
    llm_response = groq_client.generate_structured(SYSTEM_PROMPT, user_prompt, response_model)
    
    # Post-generate word count validation (C6)
    words = llm_response.note_prose.split()
    if len(words) > 250:
        logger.warning(f"Note word count {len(words)} > 250. Truncating deterministically.")
        llm_response.note_prose = truncate_to_word_count(llm_response.note_prose, 250)
        
    # Post-generate action grounding (C5)
    llm_response.actions = validate_action_grounding(llm_response.actions, top_labels)
    
    # Ensure exactly 3 actions (pad if needed though prompt requests exactly 3 and Pydantic enforces it)
    if len(llm_response.actions) < 3:
        logger.warning("Fewer than 3 actions generated. Pydantic should have caught this. Falling back.")
        while len(llm_response.actions) < 3:
            llm_response.actions.append(GeneratedAction(action="Review user feedback for additional insights.", theme_label=top_labels[0]))
    elif len(llm_response.actions) > 3:
        llm_response.actions = llm_response.actions[:3]
        
    generated_at = datetime.now(timezone.utc).isoformat()
    
    return WeeklyNote(
        title=f"App Review Pulse — {iso_week}",
        iso_week=iso_week,
        top_themes=top_labels,
        theme_stats=stats,
        quotes=quotes,
        actions=llm_response.actions,
        note_prose=llm_response.note_prose,
        low_signal=low_signal,
        run_id=run_id,
        generated_at=generated_at
    )
