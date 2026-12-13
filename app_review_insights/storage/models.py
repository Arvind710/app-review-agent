from dataclasses import dataclass
from typing import Optional
from datetime import datetime

@dataclass
class ReviewRecord:
    review_id: str
    source: str
    original_id: Optional[str]
    title: Optional[str]
    text: Optional[str]
    rating: Optional[int]
    review_date: Optional[str]
    app_version: Optional[str]
    storefront: Optional[str]
    locale: Optional[str]
    iso_week: Optional[str] = None

@dataclass
class RunCheckpoint:
    run_id: str
    iso_week: str
    stage: str
    status: str
    output_pointer: Optional[str] = None
    timestamp: Optional[datetime] = None
    low_signal: Optional[int] = None

@dataclass
class ThemeRecord:
    theme_id: str
    run_id: str
    label: str
    member_count: int
    member_review_ids: list[str]

@dataclass
class LLMUsageRecord:
    ts: datetime
    minute_bucket: str
    day_bucket: str
    tokens_used: int
    request_count: int
    id: Optional[int] = None

@dataclass
class FilterAuditRecord:
    review_id: str
    reason: str
    run_id: Optional[str] = None

@dataclass
class ArtifactRecord:
    artifact_id: str
    run_id: str
    artifact_type: str
    content: str

