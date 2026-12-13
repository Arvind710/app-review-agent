"""Exports logic: quote validation and MCP integration (arch §2.8).

Reuses the pipeline's streamable-HTTP MCP clients (publish/mcp_http_client.py)
so the dashboard exports go through the same authenticated endpoints that the
weekly digest already uses. Email is draft-only (C-10): a human reviews and
hits send in Gmail.
"""
from typing import List, Dict
from dashboard.db import ReadOnlyDB

ALLOWED_MCP_TOOLS = {"google_docs_append", "gmail_draft_email"}

class QuoteValidationError(Exception):
    pass

class ExportError(Exception):
    pass

def validate_quotes(db: ReadOnlyDB, quotes: List[Dict]) -> None:
    """
    Substring-validate every quote via the raw DB.
    Reject if tampered.
    `quotes` is a list of dicts: {"review_id": "...", "text": "..."}
    """
    for q in quotes:
        review_id = q.get("review_id")
        selected_text = q.get("text", "").strip()
        if not review_id or not selected_text:
            raise QuoteValidationError(f"Invalid quote object: {q}")

        row = db.one("SELECT text FROM reviews WHERE review_id = ?", [review_id])
        if not row:
            raise QuoteValidationError(f"Review not found: {review_id}")

        raw_text = row["text"]
        if selected_text not in raw_text:
            raise QuoteValidationError(
                f"Quote validation failed for review {review_id}. "
                f"Selected text not found in original review."
            )

def compose_pack(quotes: List[Dict], title: str = "Voice of Customer Export") -> str:
    """Compose the quote pack into a string for export."""
    lines = [f"# {title}\n"]
    for i, q in enumerate(quotes, 1):
        lines.append(f"## Quote {i}")
        lines.append(f"> {q.get('text', '')}\n")
        lines.append(f"*Review ID: {q.get('review_id')}*")
        lines.append(f"*Rating: {q.get('rating', 'N/A')}*")
        lines.append(f"*Theme: {q.get('theme', 'N/A')}*\n")
    return "\n".join(lines)


def _pipeline_config():
    """The MCP endpoints and key live in the pipeline's .env-backed config."""
    try:
        from app_review_insights.config import load_config
        return load_config()
    except Exception as e:
        raise ExportError(f"Pipeline config unavailable (check .env): {e}")


def export_to_docs(quotes: List[Dict], doc_id: str, db: ReadOnlyDB, title: str = "VoC Export") -> str:
    """Validate quotes and append them to a Google Doc via the MCP server.

    Falls back to the configured GOOGLE_DOC_ID when doc_id is blank.
    """
    validate_quotes(db, quotes)
    pack = compose_pack(quotes, title)

    cfg = _pipeline_config()
    target_doc = (doc_id or "").strip() or cfg.google_doc_id
    if not target_doc:
        raise ExportError("No Google Doc ID provided and GOOGLE_DOC_ID is not configured.")
    if not cfg.docs_mcp_endpoint:
        raise ExportError("DOCS_MCP_ENDPOINT is not configured.")

    from app_review_insights.publish.mcp_http_client import McpHttpDocsClient
    try:
        return McpHttpDocsClient(cfg.docs_mcp_endpoint, cfg.mcp_api_key).append_doc(target_doc, pack)
    except Exception as e:
        raise ExportError(f"MCP docs export failed: {e}")


def draft_email(quotes: List[Dict], to: str, db: ReadOnlyDB, subject: str = "Voice of customer quotes") -> str:
    """Validate quotes and create a Gmail draft (never sends) via the MCP server.

    Falls back to the configured recipient_email when `to` is blank.
    """
    validate_quotes(db, quotes)
    pack = compose_pack(quotes, subject)

    cfg = _pipeline_config()
    recipient = (to or "").strip() or cfg.recipient_email
    if not recipient:
        raise ExportError("No recipient provided and recipient_email is not configured.")
    if not cfg.gmail_mcp_endpoint:
        raise ExportError("GMAIL_MCP_ENDPOINT is not configured.")

    from app_review_insights.publish.mcp_http_client import McpHttpGmailClient
    try:
        return McpHttpGmailClient(cfg.gmail_mcp_endpoint, cfg.mcp_api_key).create_draft(subject, pack, recipient)
    except Exception as e:
        raise ExportError(f"MCP email draft failed: {e}")
