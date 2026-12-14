import typer
from app_review_insights.publish.idempotency import already_delivered
import logging
import sys
import uuid
from datetime import datetime, timedelta
from app_review_insights.config import load_config
from app_review_insights.storage.db import Storage
from app_review_insights.llm.factory import make_llm_client
from app_review_insights.publish.docs_mcp import DocsClient
from app_review_insights.publish.gmail_mcp import GmailClient
from app_review_insights.publish.mcp_http_client import McpHttpDocsClient, McpHttpGmailClient
from app_review_insights.orchestrate.pipeline import Pipeline

def last_complete_week(now: datetime = None) -> str:
    """The most recent ISO week that has ended (Monday-Sunday, UTC). The scheduled
    run fires Monday 06:00 UTC, so this is the week that just finished, never the
    six-hour-old current one."""
    now = now or datetime.utcnow()
    last_sunday = now - timedelta(days=now.isoweekday())
    year, week_num, _ = last_sunday.isocalendar()
    return f"{year}-W{week_num:02d}"


app = typer.Typer(help="App Review Analyst Agent")

logger = logging.getLogger(__name__)

class DummyDocsClient(DocsClient):
    def append_doc(self, document_id: str, content: str) -> str:
        logger.warning(f"[DUMMY] append_doc: {document_id}")
        return document_id
    def replace_section(self, document_id: str, heading: str, content: str) -> str:
        logger.warning(f"[DUMMY] replace_section: {heading}")
        return document_id

class DummyGmailClient(GmailClient):
    def create_draft(self, subject: str, body: str, to: str) -> str:
        logger.warning(f"[DUMMY] create_draft: {subject}")
        return f"draft_{uuid.uuid4().hex[:8]}"
    def update_draft(self, draft_id: str, subject: str, body: str, to: str) -> None:
        logger.warning(f"[DUMMY] update_draft: {draft_id}")
    def send_email(self, subject: str, body: str, to: str) -> str:
        logger.warning(f"[DUMMY] send_email: {subject} to {to}")
        return f"sent_{uuid.uuid4().hex[:8]}"

@app.command()
def run(
    dry_run: bool = typer.Option(False, "--dry-run", help="Run without side effects"),
    week: str = typer.Option(None, "--week", help="ISO week (e.g. 2026-W28) to run for"),
    no_publish: bool = typer.Option(False, "--no-publish", help="Analyse and store only; no Doc entry or email draft (for backfills)"),
    force: bool = typer.Option(False, "--force", help="Run and deliver again even if this week's pulse was already delivered")
):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    
    try:
        config = load_config()
    except Exception as e:
        logger.error(f"Configuration error: {e}")
        sys.exit(1)
        
    storage = Storage()
    
    groq_client = make_llm_client(config, storage)  # Claude by default; see llm_provider
    
    if config.docs_mcp_endpoint and config.google_doc_id:
        logger.info(f"Using real Docs MCP client at {config.docs_mcp_endpoint}")
        docs_client = McpHttpDocsClient(config.docs_mcp_endpoint, config.mcp_api_key)
    else:
        logger.warning("No Docs MCP endpoint configured, using dummy fallback")
        docs_client = DummyDocsClient()
        
    if config.gmail_mcp_endpoint:
        logger.info(f"Using real Gmail MCP client at {config.gmail_mcp_endpoint}")
        gmail_client = McpHttpGmailClient(config.gmail_mcp_endpoint, config.mcp_api_key)
    else:
        logger.warning("No Gmail MCP endpoint configured, using dummy fallback")
        gmail_client = DummyGmailClient()
    
    pipeline = Pipeline(
        config=config,
        storage=storage,
        groq_client=groq_client,
        docs_client=docs_client,
        gmail_client=gmail_client
    )
    
    if not week:
        week = last_complete_week()

    # One pulse per week: a second run for a delivered week (a late or backup
    # scheduled run) stops here instead of rewriting the pulse and emailing again.
    if not (dry_run or no_publish or force) and already_delivered(storage, week):
        logger.info(f"{week}'s pulse was already delivered; nothing to do. Use --force to run it again.")
        return
        
    run_id = f"run_{uuid.uuid4().hex}"
    logger.info(f"Starting pipeline run for {week} (run_id: {run_id})")
    
    try:
        pipeline.run(run_id=run_id, iso_week=week, dry_run=dry_run, publish=not no_publish)
    except Exception as e:
        logger.error(f"Pipeline execution failed: {e}")
        sys.exit(1)

    # Stages that fail or defer (publish errors, Groq budget) log and return rather
    # than raise. Exit non-zero so a scheduled run that published nothing shows red.
    if not dry_run:
        checkpoint = storage.get_or_create_run(run_id, week)
        if not (checkpoint.stage == "done" and checkpoint.status == "completed"):
            logger.error(f"Run for {week} stopped at stage '{checkpoint.stage}' ({checkpoint.status}).")
            sys.exit(1)
    logger.info("Pipeline execution completed.")

@app.command()
def delivered(week: str = typer.Option(None, "--week", help="ISO week; default the last complete week")):
    """Print true if the week's pulse was already delivered, else false (the weekly
    workflow checks this first, so hourly retries stop once a week is done)."""
    print("true" if already_delivered(Storage(), week or last_complete_week()) else "false")


@app.command()
def status():
    """Show the last 5 runs and the stage each reached"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    storage = Storage()
    with storage._get_connection() as conn:
        cursor = conn.execute("SELECT * FROM runs ORDER BY timestamp DESC LIMIT 5")
        for row in cursor:
            print(f"[{row['timestamp']}] Week: {row['iso_week']} - Stage: {row['stage']} - Status: {row['status']}")

@app.command()
def retry(week: str):
    """Resume a specific failed week"""
    run(dry_run=False, week=week, no_publish=False)

if __name__ == "__main__":
    app()
