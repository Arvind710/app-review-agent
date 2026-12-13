import logging
from typing import Protocol, Optional

from app_review_insights.publish.idempotency import IdempotencyManager

logger = logging.getLogger(__name__)

class GmailClient(Protocol):
    """
    Protocol for Gmail MCP client.

    Draft-only by design (constraint C-10): the pulse email is created as a
    draft the recipient sends themselves. There is deliberately no send
    capability on this protocol.
    """
    def create_draft(self, subject: str, body: str, to: str) -> str:
        ...

    def update_draft(self, draft_id: str, subject: str, body: str, to: str) -> None:
        ...

class GmailDraftCreator:
    """Creates (or updates) the weekly pulse draft via the MCP server."""

    def __init__(self, client: GmailClient, idempotency_manager: IdempotencyManager, default_recipient: str):
        self.client = client
        self.idempotency_manager = idempotency_manager
        self.default_recipient = default_recipient

    def create_or_update_draft(
        self,
        iso_week: str,
        run_id: str,
        subject: str,
        intro: str,
        doc_url: Optional[str] = None,
        dashboard_url: Optional[str] = None,
    ) -> Optional[str]:
        """Create the pulse draft, or update the existing one for this week.
        Returns the draft id, or None if skipped."""
        if not doc_url:
            logger.warning("Skipping email draft: No Doc URL provided (publish failed or deferred).")
            return None

        body = f"{intro}\n\nRead this week's pulse: {doc_url}"
        if dashboard_url:
            body += f"\nExplore trends and the reviews behind it: {dashboard_url}"

        draft_id = self.idempotency_manager.get_published_id("gmail_draft_id", iso_week)
        try:
            if draft_id:
                logger.info(f"Updating existing pulse draft {draft_id} for week {iso_week}")
                self.client.update_draft(draft_id, subject=subject, body=body, to=self.default_recipient)
                return draft_id

            logger.info(f"Creating pulse draft for week {iso_week} to {self.default_recipient}")
            draft_id = self.client.create_draft(subject=subject, body=body, to=self.default_recipient)
            self.idempotency_manager.save_published_id("gmail_draft_id", iso_week, run_id, draft_id)
            return draft_id
        except Exception as e:
            logger.error(f"Failed to create/update email draft: {e}")
            raise

# Backwards-compatible alias for older imports.
GmailPublisher = GmailDraftCreator
