from typing import List, Tuple, Dict
from app_review_insights.ingest.base import RawReview
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import FilterAuditRecord, ArtifactRecord
import datetime
import json
from app_review_insights.normalize.mapper import map_raw_to_record
from app_review_insights.normalize.filters import (
    min_word_count_filter,
    emoji_filter,
    hindi_language_filter
)
from app_review_insights.pii.scrub import scrub_text, ScrubError

def process_reviews(raw_reviews: List[RawReview], storage: Storage, min_words: int = 8, run_id: str = None) -> Tuple[int, int, Dict[str, int]]:
    """
    Process a list of RawReviews: map, filter, scrub PII, dedup, and persist.
    Returns (admitted_count, rejected_count, pii_audit_counts).
    """
    admitted_count = 0
    rejected_count = 0
    total_audit_counts = {}
    admitted_reviews = []
    rejected_audits = []

    for raw in raw_reviews:
        # 1. Map to canonical schema (generates review_id, drops PII fields)
        record = map_raw_to_record(raw)
        
        # Combine title and text for filter checks
        full_text = f"{record.title or ''} {record.text or ''}".strip()
        
        # 2. Admission Filters (run in order, break on first failure)
        reason = None
        
        if not min_word_count_filter(full_text, min_words=min_words):
            reason = "too_short"
        elif not emoji_filter(full_text):
            reason = "has_emoji"
        elif not hindi_language_filter(full_text):
            reason = "hindi_language"
            
        # 3. PII Scrubbing
        if not reason:
            try:
                scrubbed_title, title_audit = scrub_text(record.title)
                scrubbed_text, text_audit = scrub_text(record.text)
                
                record.title = scrubbed_title
                record.text = scrubbed_text
                
                # Merge audit counts
                for category, count in title_audit.items():
                    total_audit_counts[category] = total_audit_counts.get(category, 0) + count
                for category, count in text_audit.items():
                    total_audit_counts[category] = total_audit_counts.get(category, 0) + count
                    
            except ScrubError:
                reason = "pii_quarantine"

        # 4. Prepare Persistence
        if reason:
            # Rejected: write to filter_audit, do not persist text in reviews
            audit_record = FilterAuditRecord(review_id=record.review_id, reason=reason, run_id=run_id)
            rejected_audits.append(audit_record)
            rejected_count += 1
        else:
            # Admitted: add to batch
            if record.review_date:
                try:
                    # ISO week format: YYYY-Www
                    d = datetime.datetime.strptime(record.review_date[:10], "%Y-%m-%d").date()
                    y, w, _ = d.isocalendar()
                    record.iso_week = f"{y}-W{w:02d}"
                except ValueError:
                    pass
            admitted_reviews.append(record)
            admitted_count += 1
            
    # 5. Persist in batches to avoid SQLite locking issues
    if admitted_reviews:
        storage.upsert_reviews_batch(admitted_reviews)
    if rejected_audits:
        storage.save_filter_audits_batch(rejected_audits)
        
    if run_id:
        storage.save_artifact(ArtifactRecord(
            artifact_id=f"scrub_{run_id}",
            run_id=run_id,
            artifact_type="scrub_report",
            content=json.dumps(total_audit_counts)
        ))
            
    return admitted_count, rejected_count, total_audit_counts
