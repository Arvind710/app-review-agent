import re

PII_RULES = {
    'email': re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'),
    'phone': re.compile(r'(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}'),
    'url': re.compile(r'https?://[^\s]+'),
    'handle': re.compile(r'@[a-zA-Z0-9_]+'),
    'account_number': re.compile(r'\b(?:acc|account|order|id)\s*(?:no|number|#)?\s*[:\-]?\s*[a-zA-Z0-9-]{6,}\b', re.IGNORECASE),
    'digit_run': re.compile(r'\b\d{5,}\b'),
    'name': re.compile(r'\b(?:name is|I am|I\'m|Mr\.|Mrs\.|Ms\.)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\b', re.IGNORECASE),
}
