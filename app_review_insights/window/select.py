from datetime import datetime, timedelta
from typing import List, Tuple
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ReviewRecord
from app_review_insights.config import Settings

def get_windowed_reviews(storage: Storage, run_date: datetime, config: Settings) -> Tuple[List[ReviewRecord], bool]:
    """
    Select the in-window review set for the current run (rolling 8-12 weeks).
    Returns (valid_reviews, is_low_signal).
    """
    window_weeks = config.window_weeks
    # Clamp to 8-12
    if window_weeks < 8:
        window_weeks = 8
    elif window_weeks > 12:
        window_weeks = 12
        
    window_start = run_date - timedelta(weeks=window_weeks)
    
    # Storage expects string date (e.g. YYYY-MM-DDTHH:MM:SSZ)
    # Format according to what we expect in DB.
    window_start_str = window_start.isoformat()
    run_date_str = run_date.isoformat()
    
    # get_window fetches review_date >= window_start
    reviews = storage.get_window(window_start_str)
    
    # Filter out garbage future dates (review_date > run_date)
    valid_reviews = [r for r in reviews if r.review_date and r.review_date <= run_date_str]
    
    is_low_signal = len(valid_reviews) < config.low_signal_threshold
    
    return valid_reviews, is_low_signal
