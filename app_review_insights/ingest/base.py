from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Protocol, List
import logging

logger = logging.getLogger(__name__)

@dataclass
class RawReview:
    id: str
    source: str
    title: str
    text: str
    rating: int
    date: datetime
    version: Optional[str] = None
    author: Optional[str] = None
    country: Optional[str] = None

class ReviewSource(Protocol):
    def fetch(self, window_start: datetime, window_end: datetime) -> List[RawReview]:
        """Fetch reviews within the given window."""
        ...
