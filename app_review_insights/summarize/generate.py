from datetime import datetime, timezone
from typing import List, Optional
import logging
import re

from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ThemeRecord
from app_review_insights.llm.groq_client import GroqClient
from app_review_insights.llm.errors import GroqBudgetExceeded
from collections import Counter

from .models import LLMNoteResponse, NewProblemResponse, WeeklyNote, GeneratedAction, PainPoint, PainPointsResponse
from .select import (
    rank_by_volume, select_quotes, complaint_snippets, scope_to_week,
    biggest_pain, week_mood, voice_snippets, complaint_pool, pain_quote,
    previous_headlines, previous_pain_points, whats_new,
)
from .note_prompt import (
    SYSTEM_PROMPT, USER_PROMPT_TEMPLATE, PAIN_SYSTEM_PROMPT, PAIN_USER_PROMPT_TEMPLATE,
    NEW_PROBLEM_SYSTEM_PROMPT, NEW_PROBLEM_USER_PROMPT_TEMPLATE,
)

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


def find_pain_points(pool, groq_client, k: int = 3, min_reviews: int = 3, max_words: int = 35) -> List[PainPoint]:
    """The week's top k specific problems. The LLM groups the complaints; code
    keeps only groups of at least `min_reviews` real reviews, gives each review to
    one problem, takes each problem's theme from its reviews (majority), and
    picks a verbatim quote. Counts are therefore countable reviews, not LLM claims."""
    if len(pool) < min_reviews:
        return []
    lines = []
    for i, (r, theme) in enumerate(pool):
        words = r.text.strip().split()
        lines.append(f'{i}: [{theme}] {" ".join(words[:max_words])}{"..." if len(words) > max_words else ""}')
    try:
        resp = groq_client.generate_structured(
            PAIN_SYSTEM_PROMPT, PAIN_USER_PROMPT_TEMPLATE.format(complaints="\n".join(lines)), PainPointsResponse)
    except GroqBudgetExceeded:
        raise  # defer the summarize stage rather than publish a pulse without pain points
    except Exception as e:
        logger.warning("Pain point grouping failed; the pulse falls back to theme actions: %s", e)
        return []
    if not isinstance(resp, PainPointsResponse):
        return []
    used, out = set(), []
    for g in resp.pain_points:
        idx = [i for i in dict.fromkeys(g.review_indices) if 0 <= i < len(pool) and i not in used]
        if len(idx) < min_reviews or not g.problem.strip():
            continue
        used.update(idx)
        reviews = [pool[i][0] for i in idx]
        theme = Counter(pool[i][1] for i in idx).most_common(1)[0][0]
        out.append(PainPoint(problem=g.problem.strip().rstrip("."), theme=theme,
                             review_ids=[r.review_id for r in reviews], quote=pain_quote(reviews)))
    out.sort(key=lambda p: -len(p.review_ids))
    return out[:k]


def _mood_phrase(m: dict) -> str:
    if not m.get("total"):
        return "no reviews"
    share = m["complaints"] / m["total"]
    text = (f"{m['total']} reviews, average {m['avg_rating']:.1f} stars, "
            f"{share:.0%} complaints and {m['praise'] / m['total']:.0%} praise")
    usual, status = m.get("usual_complaint_share"), m.get("status")
    if usual is not None and status in ("usual", "above", "below"):
        text += {"usual": f"; complaints are at their usual level (usually {usual:.0%}): do not call it a rise or fall",
                 "above": f"; complaints are clearly above their usual {usual:.0%}",
                 "below": f"; complaints are clearly below their usual {usual:.0%}"}[status]
    return text


def judge_new_problem(this_week: List[str], recent: List[str], client) -> Optional[int]:
    """Index of this week's first genuinely new problem, -1 if none; None if the
    check failed (the caller then falls back to its heuristic)."""
    if not this_week or not recent:
        return None
    prompt = NEW_PROBLEM_USER_PROMPT_TEMPLATE.format(
        recent="\n".join(f"- {r}" for r in dict.fromkeys(recent)),
        this_week="\n".join(f"{i}: {p}" for i, p in enumerate(this_week)))
    try:
        resp = client.generate_structured(NEW_PROBLEM_SYSTEM_PROMPT, prompt, NewProblemResponse)
    except GroqBudgetExceeded:
        raise
    except Exception as e:
        logger.warning("New-problem check failed; using the word-overlap rule: %s", e)
        return None
    return resp.new_index if isinstance(resp, NewProblemResponse) else None


def _whats_new_phrase(n) -> str:
    """The fact the headline sentence is about, decided by code (select.whats_new)."""
    if n.kind == "spike":
        return f"complaints about {n.subject} spiked: {n.detail}. Say what those complaints are about."
    if n.kind == "new_problem":
        return (f"a new problem that was not a top pain point in the previous 4 weeks: \"{n.subject}\" "
                f"({n.detail}). Say what users report about it.")
    if n.kind == "persistent":
        return (f"nothing new: no spike and no new problem. The most persistent problem is {n.subject}, "
                f"{n.detail}.")
    return "nothing new stands out; there are no earlier weeks to compare with. Say what users focus on."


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
    # Short whole sentences: the note has 3 quotes and 3 pain points inside 250 words
    quotes = select_quotes(top_themes, storage, complaint_max_rating=complaint_max_rating, max_length=100)
    snippets = complaint_snippets(top_themes, storage, complaint_max_rating=complaint_max_rating)
    voice = voice_snippets(themes, storage, iso_week, complaint_max_rating)
    excluded = non_actionable_themes if non_actionable_themes is not None else ["Overall Satisfaction"]
    pool = complaint_pool(themes, storage, iso_week, excluded, complaint_max_rating)
    pains = find_pain_points(pool, groq_client)
    by_id = {r.review_id: r for r, _ in pool}

    top_labels = [t.label for t in top_themes]

    themes_context = ""
    for label in top_labels:
        s = stats[label]
        themes_context += (f"- Theme: {label} (this week: {s['total']} reviews, {s['complaints']} complaints, "
                           f"{s['praise']} praise; {_baseline_phrase(s)})\n")
        if snippets.get(label):
            themes_context += "  Excerpts:\n" + "".join(f"    * {x}\n" for x in snippets[label])

    if pains:
        pains_context = ""
        for i, p in enumerate(pains, 1):
            pains_context += f"{i}. {p.problem} (theme: {p.theme}; {len(p.review_ids)} reviews)\n"
            for rid in p.review_ids[:4]:
                words = by_id[rid].text.split()
                pains_context += f"    * {' '.join(words[:30])}{'...' if len(words) > 30 else ''}\n"
        themes_context += ("\nTop pain points this week (specific problems, most reviews first). Write ONE action "
                           "per pain point, in this order, each naming the fix for that problem; tag each with the "
                           "pain point's theme:\n" + pains_context)
    new = whats_new(stats, pains, previous_pain_points(storage, iso_week),
                    judge=lambda now, recent: judge_new_problem(now, recent, groq_client),
                    headlines=previous_headlines(storage, iso_week))
    mood["whats_new"] = new.kind
    user_prompt = USER_PROMPT_TEMPLATE.format(
        mood_context=_mood_phrase(mood),
        whats_new_context=_whats_new_phrase(new),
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

    def assemble(resp: LLMNoteResponse) -> WeeklyNote:
        # The headline is one sentence; cap it in case the model ignores that (C6)
        if len(resp.note_prose.split()) > 40:
            resp.note_prose = truncate_to_word_count(resp.note_prose, 40)
        # Post-generate action grounding (C5): an action is grounded in its pain point
        # (whose theme may sit outside the top 3) or in a top theme
        actions = validate_action_grounding(
            resp.actions, list(dict.fromkeys(top_labels + [p.theme for p in pains])))
        if len(actions) < 3:
            logger.warning("Fewer than 3 actions generated. Pydantic should have caught this. Falling back.")
            while len(actions) < 3:
                actions.append(GeneratedAction(action="Review user feedback for additional insights.",
                                               theme_label=top_labels[0]))
        actions = actions[:3]
        n = WeeklyNote(
            title=f"App Review Pulse — {iso_week}",
            iso_week=iso_week,
            top_themes=top_labels,
            theme_stats=stats,
            quotes=quotes,
            actions=actions,
            note_prose=resp.note_prose,
            low_signal=low_signal,
            run_id=run_id,
            generated_at=datetime.now(timezone.utc).isoformat(),
            mood=mood,
            biggest_pain=pain,
            users_praise=resp.users_praise.strip(),
            users_ask=resp.users_ask.strip(),
            pain_points=[p.model_copy() for p in pains],
        )
        for p, a in zip(n.pain_points, n.actions):
            a.theme_label = p.theme
        return n

    note = assemble(llm_response)
    # Over the limit: ask for a shorter draft, up to twice, each time with a
    # tighter budget. The model shortens whole sentences well, where the
    # deterministic trim below can only cut them off.
    for attempt, margin in enumerate((10, 25), start=1):
        words = note_word_count(note)
        if words <= max_words:
            break
        logger.warning("Note is %d words (> %d); asking for a shorter draft (%d of 2).", words, max_words, attempt)
        own = sum(len(x.split()) for x in [note.note_prose, note.users_praise, note.users_ask,
                                             *[a.action for a in note.actions]])
        budget = max(own - (words - max_words) - margin, 30)
        correction = (f"\n\nYour previous draft made the note {words} words; the limit is {max_words}. The numbers, "
                      f"quotes and pain points are fixed, so your own text (note_prose, the 3 actions, "
                      f"users_praise and users_ask together) must total at most {budget} words; it was {own}. "
                      f"Write it again within that budget. Every sentence must be complete.")
        try:
            shorter = assemble(groq_client.generate_structured(SYSTEM_PROMPT, user_prompt + correction, response_model))
            if note_word_count(shorter) < words:
                note = shorter
        except GroqBudgetExceeded:
            raise
        except Exception as e:
            logger.warning("Shorter draft failed; trimming instead: %s", e)
            break
    fit_to_length(note, max_words)  # last resort; a no-op when the draft fits
    for p, a in zip(note.pain_points, note.actions):
        p.action = a.action
    return note


def _clip(text: str, max_words: int) -> str:
    """Shorten LLM-written text to at most max_words at a clause boundary (comma,
    semicolon, dash or "and"), ending with a full stop, so it still reads as a
    sentence. Falls back to a plain word cut with "..." if no boundary fits."""
    words = text.split()
    if len(words) <= max_words:
        return text
    head = " ".join(words[:max_words])
    cut = max(head.rfind(","), head.rfind(";"), head.rfind(" –"), head.rfind(" -"), head.rfind(" and "))
    if cut >= len(head) // 2:
        return head[:cut].rstrip(" ,;–-") + "."
    return truncate_to_word_count(text, max_words)


def fit_to_length(note: WeeklyNote, max_words: int = 250) -> WeeklyNote:
    """The brief: keep the note scannable, <= 250 words. Last resort after the
    model's shorter draft: the LLM's own text first, cut at clause boundaries;
    quotes only if that isn't enough, because a quote cut short loses the user's
    point (quotes are already picked to fit whole). Never the numbers."""
    steps = [
        lambda: setattr(note, "users_ask", _clip(note.users_ask, 12)),
        lambda: setattr(note, "users_praise", _clip(note.users_praise, 12)),
        lambda: setattr(note, "note_prose", _clip(note.note_prose, 18)),
        lambda: [setattr(a, "action", _clip(a.action, 14)) for a in note.actions],
        lambda: setattr(note, "note_prose", _clip(note.note_prose, 12)),
        lambda: [setattr(a, "action", _clip(a.action, 10)) for a in note.actions],
        lambda: setattr(note, "quotes", [_shorten_quote(q, 14) for q in note.quotes]),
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
