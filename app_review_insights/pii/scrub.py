from typing import Tuple, Dict, Optional
from app_review_insights.pii.rules import PII_RULES

class ScrubError(Exception):
    """Exception raised when scrubbing encounters an unexpected error."""
    pass

def scrub_text(text: Optional[str]) -> Tuple[Optional[str], Dict[str, int]]:
    """
    Scrubs text for PII based on PII_RULES.
    Returns (scrubbed_text, audit_counts).
    If an error occurs (e.g. pathological input), raises ScrubError.
    """
    if not text:
        return text, {}
    
    audit_counts = {}
    scrubbed_text = text
    
    try:
        for category, pattern in PII_RULES.items():
            # subn returns a tuple: (new_string, number_of_subs_made)
            scrubbed_text, n = pattern.subn(f'[REDACTED_{category.upper()}]', scrubbed_text)
            if n > 0:
                audit_counts[category] = audit_counts.get(category, 0) + n
                
    except Exception as e:
        raise ScrubError(f"Error scrubbing text: {e}")
        
    return scrubbed_text, audit_counts
