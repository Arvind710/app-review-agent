import logging
import requests
from datetime import datetime
from typing import List
import time

from .base import RawReview, ReviewSource

logger = logging.getLogger(__name__)

class AppStoreSource(ReviewSource):
    def __init__(self, app_id: str, storefronts: List[str]):
        self.app_id = app_id
        self.storefronts = storefronts
        self.max_retries = 3

    def fetch(self, window_start: datetime, window_end: datetime) -> List[RawReview]:
        all_reviews = []
        for storefront in self.storefronts:
            logger.info(f"Fetching from App Store storefront: {storefront}")
            try:
                store_reviews = self._fetch_storefront(storefront, window_start, window_end)
                all_reviews.extend(store_reviews)
            except Exception as e:
                logger.error(f"Failed to fetch from storefront {storefront}: {e}")
                # test_storefront_isolation: one bad storefront among good -> others succeed, failing one logged.
                continue
        return all_reviews

    def _fetch_storefront(self, storefront: str, window_start: datetime, window_end: datetime) -> List[RawReview]:
        reviews = []
        page = 1
        
        while page <= 10:  # Arbitrary limit to prevent infinite loops if API changes
            url = f"https://itunes.apple.com/{storefront}/rss/customerreviews/page={page}/id={self.app_id}/sortby=mostrecent/json"
            
            for attempt in range(self.max_retries):
                try:
                    response = requests.get(url, timeout=10)
                    response.raise_for_status()
                    data = response.json()
                    break
                except (requests.RequestException, ValueError) as e:
                    if attempt == self.max_retries - 1:
                        logger.error(f"Failed to fetch {url} after {self.max_retries} attempts: {e}")
                        raise  # Raise so the caller (fetch) logs the gap
                    time.sleep(2 ** attempt)
            
            feed = data.get('feed', {})
            entries = feed.get('entry', [])
            
            if not entries:
                # test_appstore_empty: Zero-review storefront -> empty list, no raise
                break
                
            # Usually the first entry is metadata, but let's check
            if isinstance(entries, dict):
                # Sometimes entry is just a single object if there's only 1 review
                entries = [entries]
                
            parsed_count = 0
            exhausted = False
            for entry in entries:
                if 'author' not in entry:
                    continue  # Skip metadata entry which usually lacks author
                    
                parsed_count += 1
                try:
                    # Date format: 2026-07-10T02:18:49-07:00
                    date_str = entry.get('updated', {}).get('label', '')
                    if not date_str:
                        continue
                    
                    # Simplify parsing by ignoring timezone offset, or parsing it
                    review_date = datetime.fromisoformat(date_str)
                    if review_date.tzinfo is not None:
                        review_date = review_date.replace(tzinfo=None)
                    
                    if review_date < window_start:
                        logger.info(f"Feed exhausted before window for {storefront} at page {page}")
                        exhausted = True
                        break
                        
                    if review_date <= window_end:
                        review = RawReview(
                            id=entry.get('id', {}).get('label', ''),
                            source=f"app_store_{storefront}",
                            title=entry.get('title', {}).get('label', ''),
                            text=entry.get('content', {}).get('label', ''),
                            rating=int(entry.get('im:rating', {}).get('label', '0')),
                            date=review_date,
                            version=entry.get('im:version', {}).get('label', ''),
                            author=entry.get('author', {}).get('name', {}).get('label', ''),
                            country=storefront
                        )
                        reviews.append(review)
                except Exception as e:
                    logger.warning(f"Error parsing entry: {e}")
                    
            if exhausted or parsed_count == 0:
                break
                
            # Pagination logic for iTunes RSS
            links = feed.get('link', [])
            has_next = any(link.get('attributes', {}).get('rel') == 'next' for link in links)
            if not has_next:
                break
                
            page += 1
            
        return reviews
