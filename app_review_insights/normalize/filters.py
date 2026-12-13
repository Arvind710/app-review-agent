import string
import emoji
import re

def strip_punctuation(text: str) -> str:
    """Replace punctuation with space in text."""
    return text.translate(str.maketrans(string.punctuation, " " * len(string.punctuation)))

def get_word_count(text: str) -> int:
    """Return the number of words after stripping punctuation."""
    if not text:
        return 0
    clean_text = strip_punctuation(text)
    return len(clean_text.split())

def min_word_count_filter(text: str, min_words: int = 8) -> bool:
    """
    Returns True if the text has at least min_words words, False otherwise.
    (True means admit, False means reject).
    """
    return get_word_count(text) >= min_words

def emoji_filter(text: str) -> bool:
    """
    Returns True if text DOES NOT contain emoji, False if it DOES contain emoji.
    (True means admit, False means reject).
    """
    if not text:
        return True
    
    # We want to ignore variants and maybe some specific symbols.
    for item in emoji.emoji_list(text):
        e = item['emoji']
        data = emoji.EMOJI_DATA.get(e, {})
        # Emojis with variant=True default to text presentation.
        # We allow them unless they are forced to emoji presentation (\ufe0f).
        if data.get('variant', False) and '\ufe0f' not in e:
            continue
        return False
    return True

def hindi_language_filter(text: str) -> bool:
    """
    Returns True if text is NOT majority Devanagari script, False otherwise.
    (True means admit, False means reject).
    """
    if not text:
        return True
    
    # Range of Devanagari script is \u0900 to \u097F
    devanagari_chars = len(re.findall(r'[\u0900-\u097F]', text))
    
    # We compare devanagari_chars against all letter-like characters (alphabetic/script)
    # A simple proxy is to count total alphabetic characters (ignoring spaces, digits, punctuation)
    total_alpha = len(re.findall(r'[^\W\d_]', text))
    
    if total_alpha == 0:
        return True # Can't be majority Devanagari if there are no letters
        
    return (devanagari_chars / total_alpha) <= 0.5
