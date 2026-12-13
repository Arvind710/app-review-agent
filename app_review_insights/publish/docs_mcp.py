import logging
from typing import Protocol, Optional
from datetime import datetime

from app_review_insights.summarize.models import WeeklyNote
from app_review_insights.publish.idempotency import IdempotencyManager

logger = logging.getLogger(__name__)

class DocsClient(Protocol):
    def append_doc(self, document_id: str, content: str) -> str:
        ...

class DocsPublisher:
    def __init__(self, client: DocsClient, idempotency_manager: IdempotencyManager, google_doc_id: str):
        self.client = client
        self.idempotency_manager = idempotency_manager
        self.google_doc_id = google_doc_id

    def publish(self, note: WeeklyNote, rendered_markdown: str) -> Optional[str]:
        if not self.google_doc_id:
            logger.warning("No google_doc_id configured. Skipping Docs publication.")
            return None
            
        # Add a clear separator for each week's pulse report when prepending
        header = f"{'='*40}\n\n"
        footer = f"\n\n---\n*Generated at {datetime.utcnow().isoformat()} / Run ID: {note.run_id}*\n\n"
        content = header + rendered_markdown + footer
        
        # Check idempotency to prevent prepending the same week multiple times
        published_id = self.idempotency_manager.get_published_id("google_doc_id", note.iso_week)
        if published_id:
            logger.info(f"Week {note.iso_week} already published to Google Doc {self.google_doc_id}")
            return self.google_doc_id
            
        try:
            logger.info(f"Inserting week {note.iso_week} at the top of Google Doc {self.google_doc_id}")
            self.client.append_doc(self.google_doc_id, content)
            
            # Record that we successfully appended this week's report
            self.idempotency_manager.save_published_id("google_doc_id", note.iso_week, note.run_id, self.google_doc_id)
            return self.google_doc_id
        except Exception as e:
            logger.error(f"Failed to append to Google Docs: {e}")
            raise
