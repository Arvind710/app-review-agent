def estimate_tokens(text: str) -> int:
    """
    Estimate the number of tokens in a string.
    A simple heuristic is to divide the number of characters by 4.
    """
    if not text:
        return 0
    return max(1, len(text) // 4)
