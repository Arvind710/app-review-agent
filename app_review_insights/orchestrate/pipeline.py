import json
from typing import Optional
import logging
from datetime import datetime, timezone

from app_review_insights.config import Settings
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ArtifactRecord

from app_review_insights.orchestrate.checkpoint import RunManager
from app_review_insights.ingest.app_store import AppStoreSource
from app_review_insights.ingest.play_store import PlayStoreSource
from app_review_insights.normalize.pipeline import process_reviews
from app_review_insights.window.select import get_windowed_reviews
from app_review_insights.cluster.assign import ClusterAssigner
from app_review_insights.cluster.taxonomy import TaxonomyManager
from app_review_insights.summarize.generate import generate_weekly_note
from app_review_insights.summarize.render import render_markdown, dashboard_week_url
from app_review_insights.summarize.models import WeeklyNote
from app_review_insights.llm.groq_client import GroqClient
from app_review_insights.publish.docs_mcp import DocsPublisher, DocsClient
from app_review_insights.publish.gmail_mcp import GmailDraftCreator, GmailClient
from app_review_insights.publish.idempotency import IdempotencyManager, mark_delivered
from app_review_insights.llm.errors import GroqBudgetExceeded
from app_review_insights.publish.email_prompt import generate_email_content

logger = logging.getLogger(__name__)

class Pipeline:
    def __init__(
        self, 
        config: Settings, 
        storage: Storage, 
        groq_client: GroqClient,
        docs_client: DocsClient,
        gmail_client: GmailClient
    ):
        self.config = config
        self.storage = storage
        self.groq_client = groq_client
        self.docs_client = docs_client
        self.gmail_client = gmail_client
        self.run_manager = RunManager(storage)
        self.idempotency = IdempotencyManager(storage)

    @staticmethod
    def as_of(iso_week: str, now: Optional[datetime] = None) -> datetime:
        """The moment a week's run looks back from: the end of that ISO week
        (Sunday 23:59:59 UTC), or now if the week isn't over. Using the run's
        week rather than today keeps a re-run or backfill of a past week on
        that week's reviews."""
        year, week = int(iso_week[:4]), int(iso_week.split("W")[1])
        week_end = datetime.fromisocalendar(year, week, 7).replace(
            hour=23, minute=59, second=59, tzinfo=timezone.utc)
        now = now or datetime.now(timezone.utc)
        return min(now, week_end)

    def run(self, run_id: str, iso_week: str, dry_run: bool = False, publish: bool = True):
        as_of = self.as_of(iso_week)
        start_time = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
        checkpoint = self.run_manager.get_or_create_run(run_id, iso_week)
        
        if checkpoint.stage == "done" and checkpoint.status == "completed":
            logger.info(f"Run {iso_week} is already completed.")
            return

        # 1. Ingest & Normalize
        if self.run_manager.should_run_stage(checkpoint, "ingest"):
            logger.info("Starting ingest stage...")
            if not dry_run:
                try:
                    app_store = AppStoreSource(app_id=self.config.app_id, storefronts=self.config.storefronts)
                    play_store = PlayStoreSource(play_package_name=self.config.play_package_name, storefronts=self.config.storefronts, max_pages=self.config.play_max_pages)
                    raw_reviews = []
                    
                    try:
                        # Use naive UTC datetimes to match the naive review dates from ingestion adapters
                        window_end = as_of.replace(tzinfo=None)
                        window_start = window_end - __import__('datetime').timedelta(weeks=self.config.window_weeks)
                        app_reviews = app_store.fetch(window_start, window_end)
                        raw_reviews.extend(app_reviews)
                    except Exception as e:
                        logger.error(f"App Store fetch failed: {e}")
                        
                    play_failed = False
                    try:
                        play_reviews = play_store.fetch(window_start, window_end)
                        raw_reviews.extend(play_reviews)
                    except Exception as e:
                        logger.warning(f"Play Store fetch failed: {e}. Missing Play Store export.")
                        play_failed = True
                        
                    logger.info(f"Raw fetch counts before filtering: App Store={len(app_reviews) if 'app_reviews' in locals() else 0}, Play Store={len(play_reviews) if 'play_reviews' in locals() else 0}")
                        
                    self.run_manager.advance_stage(checkpoint, "ingest", output_pointer=str(len(raw_reviews)))
                    
                    # Also immediately run normalize (they are closely tied in state here)
                    admitted, rejected, audit = process_reviews(raw_reviews, self.storage, self.config.min_word_count, run_id=run_id)
                    
                    pointer = f"admitted={admitted}"
                    if play_failed:
                        self.storage.save_artifact(ArtifactRecord(
                            artifact_id=f"meta_{run_id}",
                            run_id=run_id,
                            artifact_type="run_meta",
                            content="play_failed=True"
                        ))
                    
                    self.run_manager.advance_stage(checkpoint, "normalize", output_pointer=pointer)
                    
                except Exception:
                    self.run_manager.advance_stage(checkpoint, "ingest", "failed")
                    raise

        # 2. Window
        if self.run_manager.should_run_stage(checkpoint, "window"):
            logger.info("Starting window stage...")
            if not dry_run:
                try:
                    valid_reviews, is_low_signal = get_windowed_reviews(self.storage, as_of, self.config)
                    self.storage.set_run_low_signal(run_id, int(is_low_signal))
                    self.run_manager.advance_stage(checkpoint, "window", output_pointer=str(len(valid_reviews)))
                except Exception:
                    self.run_manager.advance_stage(checkpoint, "window", "failed")
                    raise
                    
        # 3. Cluster
        if self.run_manager.should_run_stage(checkpoint, "cluster"):
            logger.info("Starting cluster stage...")
            if not dry_run:
                try:
                    valid_reviews, _ = get_windowed_reviews(self.storage, as_of, self.config)
                    taxonomy = TaxonomyManager(self.config)
                    assigner = ClusterAssigner(self.config, taxonomy, self.groq_client, label_store=self.storage)
                    themes = assigner.assign_themes(valid_reviews, run_id)
                    self.storage.save_theme_set(themes)
                    self.run_manager.advance_stage(checkpoint, "cluster")
                except GroqBudgetExceeded:
                    # Labels saved so far are cached; the next run picks up from here
                    logger.warning("Groq budget exceeded during cluster. Deferring to next run.")
                    self.run_manager.advance_stage(checkpoint, "cluster", "deferred")
                    return
                except Exception:
                    self.run_manager.advance_stage(checkpoint, "cluster", "failed")
                    raise
                    
        # 4. Summarize
        if self.run_manager.should_run_stage(checkpoint, "summarize"):
            logger.info("Starting summarize stage...")
            if not dry_run:
                try:
                    themes = self.storage.get_themes_for_run(run_id)
                    valid_reviews, is_low_signal = get_windowed_reviews(self.storage, as_of, self.config)
                    
                    # Recover play_failed flag from meta artifact
                    play_failed = False
                    meta_art = self.storage.get_artifact(f"meta_{run_id}")
                    if meta_art and "play_failed=True" in meta_art.content:
                        play_failed = True
                    
                    note = generate_weekly_note(
                        run_id, iso_week, themes, self.storage, self.groq_client,
                        low_signal=is_low_signal,
                        complaint_max_rating=self.config.complaint_max_rating,
                        non_actionable_themes=self.config.non_actionable_themes,
                    )
                    
                    # Annotate note if play failed
                    if play_failed:
                        note.note_prose += "\n\n*Note: Play Store data was unavailable for this run.*"
                        
                    rendered = render_markdown(note, dashboard_url=self.config.dashboard_url)
                    
                    artifact = ArtifactRecord(
                        artifact_id=f"note_{run_id}",
                        run_id=run_id,
                        artifact_type="markdown_note",
                        content=rendered
                    )
                    self.storage.save_artifact(artifact)
                    # Pain points with the reviews behind them, so the dashboard can show
                    # and link exactly the reviews each count is made of
                    self.storage.save_artifact(ArtifactRecord(
                        artifact_id=f"pains_{run_id}",
                        run_id=run_id,
                        artifact_type="pain_points",
                        content=json.dumps([p.model_dump() for p in note.pain_points]),
                    ))
                    
                    self.run_manager.advance_stage(checkpoint, "summarize", output_pointer=artifact.artifact_id)
                except GroqBudgetExceeded:
                    logger.warning("Groq budget exceeded during summarize. Deferring to next run.")
                    self.run_manager.advance_stage(checkpoint, "summarize", "deferred")
                    return
                except Exception:
                    self.run_manager.advance_stage(checkpoint, "summarize", "failed")
                    raise
                    
        # 5. Publish Doc
        if not publish:
            logger.info("Publishing skipped (--no-publish): no Doc entry or email draft for this run.")
        if publish and self.run_manager.should_run_stage(checkpoint, "publish_doc"):
            logger.info("Starting publish_doc stage...")
            if not dry_run:
                try:
                    artifact = self.storage.get_artifact(f"note_{run_id}")
                    if not artifact:
                        raise ValueError(f"Note artifact note_{run_id} not found")
                        
                    note = WeeklyNote(
                        title=f"App Review Pulse — {iso_week}",
                        iso_week=iso_week,
                        top_themes=[],
                        quotes=[],
                        actions=[],
                        note_prose="",
                        low_signal=False,
                        run_id=run_id,
                        generated_at=datetime.now(timezone.utc).isoformat()
                    )
                    
                    publisher = DocsPublisher(self.docs_client, self.idempotency, self.config.google_doc_id)
                    doc_id = publisher.publish(note, artifact.content)
                    
                    self.run_manager.advance_stage(checkpoint, "publish_doc", output_pointer=doc_id)
                except Exception as e:
                    self.run_manager.advance_stage(checkpoint, "publish_doc", "failed")
                    logger.error(f"Publish doc failed: {e}")
                    return

        # 6. Publish Email
        if publish and self.run_manager.should_run_stage(checkpoint, "publish_email"):
            logger.info("Starting publish_email stage...")
            if not dry_run:
                try:
                    doc_id = self.idempotency.get_published_id("google_doc_id", iso_week)
                    doc_url = f"https://docs.google.com/document/d/{doc_id}/edit" if doc_id else None
                    
                    subject = f"App Review Pulse — {iso_week}"
                    intro = "Here is the latest App Review Pulse."
                    
                    try:
                        themes = self.storage.get_themes_for_run(run_id)
                        subject, intro = generate_email_content(self.groq_client, iso_week, themes)
                    except Exception as e:
                        logger.warning(f"Failed to generate email intro with Groq: {e}. Using fallback.")
                    
                    publisher = GmailDraftCreator(self.gmail_client, self.idempotency, self.config.recipient_email)
                    draft_id = publisher.create_or_update_draft(
                        iso_week=iso_week,
                        run_id=run_id,
                        subject=subject,
                        intro=intro,
                        doc_url=doc_url,
                        dashboard_url=dashboard_week_url(self.config.dashboard_url, iso_week),
                    )

                    self.run_manager.advance_stage(checkpoint, "publish_email", output_pointer=draft_id)
                except Exception as e:
                    self.run_manager.advance_stage(checkpoint, "publish_email", "failed")
                    logger.error(f"Publish email failed: {e}")
                    return

        if not dry_run:
            self.run_manager.advance_stage(checkpoint, "done")
            if publish:
                mark_delivered(self.storage, iso_week, run_id, datetime.now(timezone.utc).isoformat())
            
            # Generate run summary
            filter_counts = self.storage.get_filter_audit_counts_since(start_time)
            tokens, reqs = self.storage.get_llm_usage_since_time(start_time)
            themes = self.storage.get_themes_for_run(run_id)
            theme_sizes = {t.label: t.member_count for t in themes}
            
            doc_id = self.idempotency.get_published_id("google_doc_id", iso_week)
            draft_id = self.idempotency.get_published_id("gmail_draft_id", iso_week)
            
            summary = (
                f"Run Summary for {iso_week} (run_id: {run_id}):\n"
                f"- Filter Drops: {filter_counts}\n"
                f"- Theme Sizes: {theme_sizes}\n"
                f"- Groq Usage: {tokens} tokens over {reqs} requests\n"
                f"- Doc ID: {doc_id}\n"
                f"- Email Draft/Sent ID: {draft_id}"
            )
            logger.info(summary)
            
            self.storage.save_artifact(ArtifactRecord(
                artifact_id=f"summary_{run_id}",
                run_id=run_id,
                artifact_type="run_summary",
                content=summary
            ))
            
            logger.info(f"Run {iso_week} completed successfully.")
