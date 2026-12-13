from pydantic import BaseModel, Field
from typing import Any, Dict, List

class GeneratedAction(BaseModel):
    action: str = Field(description="The action item to take.")
    theme_label: str = Field(description="The theme label this action is derived from.")

class LLMNoteResponse(BaseModel):
    note_prose: str = Field(description="One-sentence headline for the week (<= 30 words).")
    actions: List[GeneratedAction] = Field(description="Exactly 3 actions, grounded in the top 3 themes.", max_length=3, min_length=3)
    users_praise: str = Field("", description="What users praise this week, one sentence (<= 25 words); empty if nothing.")
    users_ask: str = Field("", description="What users ask about or find confusing, one sentence (<= 25 words); empty if nothing.")

class PainPointGroup(BaseModel):
    problem: str = Field(description="The specific problem, at most 10 words, e.g. 'Market price stops refreshing after the update'.")
    review_indices: List[int] = Field(description="Indices of every listed review that describes this problem.")


class PainPointsResponse(BaseModel):
    pain_points: List[PainPointGroup] = Field(description="The most common specific problems, most reviews first.", max_length=5)


class NewProblemResponse(BaseModel):
    new_index: int = Field(description="Index of this week's first problem that is genuinely new, or -1 if none.")


class PainPoint(BaseModel):
    """A specific problem inside this week's complaints, backed by the reviews that describe it."""
    problem: str
    theme: str                       # the theme most of its reviews belong to
    review_ids: List[str]
    quote: str = ""                  # verbatim, from one of its reviews
    action: str = ""


class WeeklyNote(BaseModel):
    title: str
    iso_week: str
    top_themes: List[str]
    # label -> {"total", "complaints", "praise", "baseline", ...}; empty for notes made before 2026-12
    theme_stats: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    quotes: List[str]
    actions: List[GeneratedAction]
    note_prose: str
    low_signal: bool
    run_id: str
    generated_at: str
    # The whole week's mood ({"total", "avg_rating", "complaints", "praise", "prev_complaint_share"})
    mood: Dict[str, Any] = Field(default_factory=dict)
    biggest_pain: str | None = None
    users_praise: str = ""
    users_ask: str = ""
    pain_points: List[PainPoint] = Field(default_factory=list)
