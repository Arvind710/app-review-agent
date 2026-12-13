import hashlib
from typing import Optional

def generate_review_id(source: str, text: Optional[str], date_str: Optional[str]) -> str:
    """
    Generate a deterministic review ID based on source, text, and date.
    Used as a fallback when the source doesn't provide an ID.
    """
    text_part = text or ""
    date_part = date_str or ""
    # Use sha256 to create a stable hash
    raw = f"{source}:{text_part}:{date_part}".encode('utf-8')
    return hashlib.sha256(raw).hexdigest()
