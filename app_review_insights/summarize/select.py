from typing import List, Dict
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ThemeRecord

def rank_top_themes(themes: List[ThemeRecord]) -> List[ThemeRecord]:
    """Rank <=5 themes and take top 3 based on member count (descending)."""
    sorted_themes = sorted(themes, key=lambda t: t.member_count, reverse=True)
    return sorted_themes[:3]

def extract_quotes(top_themes: List[ThemeRecord], storage: Storage, max_length: int = 150) -> List[str]:
    """Select up to 3 quotes (one per theme) exactly from source."""
    quotes = []
    for theme in top_themes:
        if not theme.member_review_ids:
            continue
        reviews = storage.get_reviews_by_ids(theme.member_review_ids)
        valid_reviews = [r for r in reviews if r.text and len(r.text.strip()) > 0]
        if valid_reviews:
            # Deterministic selection: longest text
            selected_review = sorted(valid_reviews, key=lambda r: len(r.text), reverse=True)[0]
            text = selected_review.text.strip()
            
            # Trim if too long, and ensure it's still a substring
            if len(text) > max_length:
                # Trim to last space before max_length to avoid word cutoff
                trimmed_idx = text.rfind(' ', 0, max_length)
                if trimmed_idx == -1:
                    trimmed_idx = max_length
                text = text[:trimmed_idx] + "..."
            
            quotes.append(text)
            
    return quotes

def validate_quote_substring(quote: str, source_texts: List[str]) -> bool:
    """Validate that a quote is an exact substring of at least one source text,
    ignoring trailing ellipses added by trimming.
    """
    clean_quote = quote[:-3] if quote.endswith("...") else quote
    for text in source_texts:
        if clean_quote in text:
            return True
    return False

def get_representative_snippets(top_themes: List[ThemeRecord], storage: Storage, max_words_per_snippet: int = 20) -> Dict[str, List[str]]:
    """Get truncated snippets for the LLM prompt to save tokens (C7)."""
    snippets = {}
    for theme in top_themes:
        if not theme.member_review_ids:
            snippets[theme.label] = []
            continue
        reviews = storage.get_reviews_by_ids(theme.member_review_ids)
        valid_reviews = [r for r in reviews if r.text and len(r.text.strip()) > 0]
        theme_snippets = []
        # Take up to 2 snippets per theme
        for r in valid_reviews[:2]:
            words = r.text.strip().split()
            if len(words) > max_words_per_snippet:
                words = words[:max_words_per_snippet]
                snippet = " ".join(words) + "..."
            else:
                snippet = r.text.strip()
            theme_snippets.append(snippet)
        snippets[theme.label] = theme_snippets
    return snippets
