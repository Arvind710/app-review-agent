from app_review_insights.ingest.base import RawReview
from app_review_insights.storage.models import ReviewRecord
from app_review_insights.normalize.dedup import generate_review_id

def map_raw_to_record(raw: RawReview) -> ReviewRecord:
    """
    Map a RawReview to the canonical ReviewRecord schema.
    Drops PII-bearing fields (author, country, etc.) from persistence.
    """
    date_str = raw.date.isoformat() if raw.date else None
    
    # Use the source ID if available, otherwise hash
    review_id = raw.id if raw.id else generate_review_id(raw.source, raw.text, date_str)
    
    return ReviewRecord(
        review_id=review_id,
        source=raw.source,
        original_id=raw.id, # Keep original ID if it was there
        title=raw.title,
        text=raw.text,
        rating=raw.rating,
        review_date=date_str,
        app_version=raw.version,
        storefront=None, # Usually enriched from source if applicable
        locale=None      # Usually enriched from source if applicable
    )
