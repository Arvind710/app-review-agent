import logging
from datetime import datetime
from typing import List

from google_play_scraper import reviews, Sort

from .base import RawReview, ReviewSource

logger = logging.getLogger(__name__)

class PlayStoreSource(ReviewSource):
    def __init__(self, play_package_name: str, storefronts: List[str], max_pages: int = 5):
        """
        :param play_package_name: The package name of the app (e.g. 'com.nextbillion.groww')
        :param storefronts: List of country codes to fetch reviews from (e.g. ['us', 'in'])
        """
        self.play_package_name = play_package_name
        self.storefronts = storefronts
        self.max_pages = max_pages

    def fetch(self, window_start: datetime, window_end: datetime) -> List[RawReview]:
        if not self.play_package_name:
            logger.warning("No Play Store package name configured. Skipping Play Store.")
            return []

        all_reviews = []
        
        for sf in self.storefronts:
            logger.info(f"Fetching from Play Store storefront: {sf}")
            try:
                # Newest first, up to max_pages pages of 1,000 reviews per storefront
                continuation_token = None
                pages_fetched = 0
                
                while pages_fetched < self.max_pages:
                    result, continuation_token = reviews(
                        self.play_package_name,
                        lang='en',
                        country=sf,
                        sort=Sort.NEWEST,
                        count=1000,
                        continuation_token=continuation_token
                    )
                    
                    if not result:
                        break
                        
                    for row in result:
                        review_date = row.get('at')
                        if not review_date:
                            continue
                            
                        if review_date < window_start or review_date > window_end:
                            continue
                            
                        review = RawReview(
                            id=row.get('reviewId', ''),
                            source=f"play_store_{sf}",
                            title="", # Google Play doesn't have review titles, just text
                            text=row.get('content', ''),
                            rating=row.get('score', 0),
                            date=review_date,
                            version=row.get('reviewCreatedVersion', ''),
                            author=row.get('userName', ''),
                            country=sf
                        )
                        all_reviews.append(review)
                        
                    pages_fetched += 1
                    if not continuation_token:
                        break
                    # Sorted newest first: once a page reaches past the window, older pages can't help
                    if min((r['at'] for r in result if r.get('at')), default=window_start) < window_start:
                        break
                        
            except Exception as e:
                logger.error(f"Error fetching from Play Store {sf}: {e}")
                
        return all_reviews
