import logging
from typing import Protocol, Optional

from app_review_insights.summarize.models import WeeklyNote
from app_review_insights.publish.idempotency import IdempotencyManager

logger = logging.getLogger(__name__)

class DocsClient(Protocol):
    def append_doc(self, document_id: str, content: str) -> str:
        ...

    def replace_section(self, document_id: str, heading: str, content: str) -> str:
        """Replace the entry that starts at `heading`; raises LookupError if absent."""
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
            
        # Each week is prepended, so a divider after it separates it from the
        # previous week. The rendered note already carries its own footer.
        content = rendered_markdown.rstrip() + "\n\n---\n"
        
        # One entry per week. The run that published it is a no-op on retry; a
        # later run of the same week (a re-run with more reviews or a newer format)
        # replaces that week's entry in place instead of adding a second one.
        marker = self.idempotency_manager.storage.get_artifact(f"google_doc_id_{note.iso_week}")
        if marker:
            if marker.run_id == note.run_id:
                logger.info(f"Week {note.iso_week} already published to Google Doc {self.google_doc_id}")
                return self.google_doc_id
            try:
                logger.info(f"Replacing week {note.iso_week}'s entry in Google Doc {self.google_doc_id}")
                self.client.replace_section(self.google_doc_id, note.title, content)
                self.idempotency_manager.save_published_id("google_doc_id", note.iso_week, note.run_id,
                                                           self.google_doc_id)
                return self.google_doc_id
            except LookupError:
                logger.warning(f"Week {note.iso_week}'s entry is no longer in the Doc; adding it at the top")

        try:
            logger.info(f"Inserting week {note.iso_week} at the top of Google Doc {self.google_doc_id}")
            self.client.append_doc(self.google_doc_id, content)
            
            # Record that we successfully appended this week's report
            self.idempotency_manager.save_published_id("google_doc_id", note.iso_week, note.run_id, self.google_doc_id)
            return self.google_doc_id
        except Exception as e:
            logger.error(f"Failed to append to Google Docs: {e}")
            raise
