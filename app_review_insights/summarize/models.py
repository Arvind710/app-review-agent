from pydantic import BaseModel, Field
from typing import Any, Dict, List

class GeneratedAction(BaseModel):
    action: str = Field(description="The action item to take.")
    theme_label: str = Field(description="The theme label this action is derived from.")

class LLMNoteResponse(BaseModel):
    note_prose: str = Field(description="The <=250-word note summarizing the top themes.")
    actions: List[GeneratedAction] = Field(description="Exactly 3 actions, grounded in the top 3 themes.", max_length=3, min_length=3)

class WeeklyNote(BaseModel):
    title: str
    iso_week: str
    top_themes: List[str]
    # label -> {"total": n, "complaints": n}; empty for notes made before 2026-12
    theme_stats: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    quotes: List[str]
    actions: List[GeneratedAction]
    note_prose: str
    low_signal: bool
    run_id: str
    generated_at: str
