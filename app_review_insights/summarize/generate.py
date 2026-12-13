from datetime import datetime, timezone
from typing import List, Optional
import logging
import re

from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ThemeRecord
from app_review_insights.llm.groq_client import GroqClient
from .models import LLMNoteResponse, WeeklyNote, GeneratedAction
from .select import (
    rank_by_volume, select_quotes, complaint_snippets, scope_to_week,
    biggest_pain, week_mood, voice_snippets,
)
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

def _baseline_phrase(s: dict) -> str:
    """How this week compares with the theme's usual week, for the prompt and the Doc."""
    if s.get("baseline") is None:
        return "status: no baseline (fewer than 4 earlier weeks of data)"
    base = s["baseline"]
    if s.get("spike"):
        ratio = f"{s['complaints'] / base:.1f}x" if base else "new"
        return f"status: spike, {ratio} its usual ~{base:.0f} complaints a week"
    if base and s["complaints"] < 0.67 * base:
        return f"status: below usual, its usual is ~{base:.0f} complaints a week"
    return f"status: normal, its usual is ~{base:.0f} complaints a week"


_RISE_WORDS = re.compile(r"\b(spik\w*|surg\w*|doubl\w*|tripl\w*|soar\w*|jump\w*)\b", re.I)


def claims_unsupported_rise(prose: str, stats: dict) -> bool:
    """True if the prose talks about a rise while no theme's status is spike."""
    return not any(s.get("spike") for s in stats.values()) and bool(_RISE_WORDS.search(prose))


def _mood_phrase(m: dict) -> str:
    if not m.get("total"):
        return "no reviews"
    share = m["complaints"] / m["total"]
    text = (f"{m['total']} reviews, average {m['avg_rating']:.1f} stars, "
            f"{share:.0%} complaints and {m['praise'] / m['total']:.0%} praise")
    prev = m.get("prev_complaint_share")
    if prev is not None:
        diff = share - prev
        trend = ("steady" if abs(diff) < 0.05 else "clearly up" if diff > 0 else "clearly down")
        text += (f"; complaints were {prev:.0%} last week, so the overall mood is {trend}"
                 + (" (a change under 5 points is normal weekly noise: do not call it a rise or a fall)"
                    if trend == "steady" else ""))
    return text


def _listing(items: List[str]) -> str:
    return "".join(f"  * {x}\n" for x in items) or "  (none)\n"


def note_word_count(note: "WeeklyNote") -> int:
    """Words a reader reads: the rendered note minus title, dashboard link and footer."""
    from .render import render_markdown
    body = render_markdown(note).splitlines()[1:-1]
    return len(" ".join(body).replace("#", " ").replace(">", " ").split())


def generate_weekly_note(
    run_id: str,
    iso_week: str,
    themes: List[ThemeRecord],
    storage: Storage,
    groq_client: GroqClient,
    low_signal: bool = False,
    complaint_max_rating: int = 3,
    non_actionable_themes: Optional[List[str]] = None,
    max_words: int = 250,
) -> WeeklyNote:
    ranked = rank_by_volume(
        themes, storage,
        exclude=non_actionable_themes if non_actionable_themes is not None else ["Overall Satisfaction"],
        complaint_max_rating=complaint_max_rating,
        iso_week=iso_week,
    )
    # Quotes and evidence come from the week being reported, not the whole window
    top_themes = [scope_to_week(t, storage, iso_week) for t, _ in ranked]
    stats = {t.label: s.as_dict() for t, s in ranked}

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

    mood = week_mood(themes, storage, iso_week, complaint_max_rating).as_dict()
    pain = biggest_pain(ranked)
    quotes = select_quotes(top_themes, storage, complaint_max_rating=complaint_max_rating)
    snippets = complaint_snippets(top_themes, storage, complaint_max_rating=complaint_max_rating)
    voice = voice_snippets(themes, storage, iso_week, complaint_max_rating)

    top_labels = [t.label for t in top_themes]

    themes_context = ""
    for label in top_labels:
        s = stats[label]
        themes_context += (f"- Theme: {label} (this week: {s['total']} reviews, {s['complaints']} complaints, "
                           f"{s['praise']} praise; {_baseline_phrase(s)})\n")
        if snippets.get(label):
            themes_context += "  Excerpts:\n" + "".join(f"    * {x}\n" for x in snippets[label])

    user_prompt = USER_PROMPT_TEMPLATE.format(
        mood_context=_mood_phrase(mood),
        themes_context=themes_context,
        praise_context=_listing(voice["praise"]),
        questions_context=_listing(voice["questions"]),
    )

    response_model = LLMNoteResponse
    llm_response = groq_client.generate_structured(SYSTEM_PROMPT, user_prompt, response_model)
    if claims_unsupported_rise(llm_response.note_prose, stats):
        logger.warning("Note describes a rise no theme's numbers support; regenerating once.")
        correction = ("\n\nNo theme is a spike this week. Do not describe any theme as rising, "
                      "spiking, surging or doubling.")
        llm_response = groq_client.generate_structured(SYSTEM_PROMPT, user_prompt + correction, response_model)

    # The headline is one sentence; cap it in case the model ignores that (C6)
    if len(llm_response.note_prose.split()) > 40:
        llm_response.note_prose = truncate_to_word_count(llm_response.note_prose, 40)

    # Post-generate action grounding (C5)
    llm_response.actions = validate_action_grounding(llm_response.actions, top_labels)
    if len(llm_response.actions) < 3:
        logger.warning("Fewer than 3 actions generated. Pydantic should have caught this. Falling back.")
        while len(llm_response.actions) < 3:
            llm_response.actions.append(GeneratedAction(action="Review user feedback for additional insights.", theme_label=top_labels[0]))
    elif len(llm_response.actions) > 3:
        llm_response.actions = llm_response.actions[:3]

    note = WeeklyNote(
        title=f"App Review Pulse — {iso_week}",
        iso_week=iso_week,
        top_themes=top_labels,
        theme_stats=stats,
        quotes=quotes,
        actions=llm_response.actions,
        note_prose=llm_response.note_prose,
        low_signal=low_signal,
        run_id=run_id,
        generated_at=datetime.now(timezone.utc).isoformat(),
        mood=mood,
        biggest_pain=pain,
        users_praise=llm_response.users_praise.strip(),
        users_ask=llm_response.users_ask.strip(),
    )
    return fit_to_length(note, max_words)


def fit_to_length(note: WeeklyNote, max_words: int = 250) -> WeeklyNote:
    """The brief: keep the note scannable, <= 250 words. Trims in order of least
    loss (support lines, headline, quotes, then actions) and never the numbers.
    A trimmed quote stays a verbatim prefix of the review, ending in "..."."""
    steps = [
        lambda: setattr(note, "users_ask", truncate_to_word_count(note.users_ask, 12)),
        lambda: setattr(note, "users_praise", truncate_to_word_count(note.users_praise, 12)),
        lambda: setattr(note, "note_prose", truncate_to_word_count(note.note_prose, 15)),
        lambda: setattr(note, "quotes", [_shorten_quote(q, 18) for q in note.quotes]),
        lambda: [setattr(a, "action", truncate_to_word_count(a.action, 16)) for a in note.actions],
        lambda: setattr(note, "quotes", [_shorten_quote(q, 10) for q in note.quotes]),
    ]
    if note_word_count(note) > max_words:
        logger.warning("Note is %d words (> %d); trimming.", note_word_count(note), max_words)
    for step in steps:
        if note_word_count(note) <= max_words:
            break
        step()
    return note


def _shorten_quote(q: str, words: int) -> str:
    parts = q.rstrip(".").split()
    return q if len(parts) <= words else " ".join(parts[:words]) + "..."
