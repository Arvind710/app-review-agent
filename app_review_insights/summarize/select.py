import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Tuple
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


# --- Pain-first selection -------------------------------------------------
# The brief asks for the themes people talk about most. Counted by volume, that is
# mostly praise ("Overall Satisfaction", "User Experience"), which gives a PM nothing
# to act on. The pulse ranks by complaints instead: reviews rated 1-3 stars.
# Recorded in docs/product-decisions.md.

RESIDUAL_LABELS = {"Unthemed", "Emergent Topic", "General Feedback"}


# Hybrid window (docs/product-decisions.md): themes are clustered over the rolling
# 8-12 week window so their names stay stable, but the pulse counts and ranks only
# the target week's reviews, and judges each theme against its own weekly average
# over the earlier weeks in the window.
MIN_BASELINE_WEEKS = 4   # fewer earlier weeks than this: no baseline yet
SPIKE_RATIO = 1.5        # this week >= 1.5x the usual week ...
SPIKE_MIN_COMPLAINTS = 10  # ... and big enough not to be noise
# A week joins a baseline only if its Play Store collection is complete. The
# Play Store is ~93% of volume (160-210 reviews in a normal week); weeks where
# only the App Store feed reached back hold a trickle that would fake a spike.
MIN_PLAY_REVIEWS_PER_WEEK = 50


@dataclass
class ThemeStats:
    total: int        # the target week's reviews in this theme
    complaints: int   # the target week's 1-3 star reviews in this theme
    baseline: Optional[float] = None  # usual complaints per week, earlier weeks with data
    baseline_weeks: int = 0

    @property
    def complaint_share(self) -> float:
        return self.complaints / self.total if self.total else 0.0

    @property
    def has_baseline(self) -> bool:
        return self.baseline is not None and self.baseline_weeks >= MIN_BASELINE_WEEKS

    @property
    def ratio(self) -> Optional[float]:
        if not self.has_baseline:
            return None
        return self.complaints / self.baseline if self.baseline else None

    @property
    def is_spike(self) -> bool:
        if not self.has_baseline or self.complaints < SPIKE_MIN_COMPLAINTS:
            return False
        return self.baseline == 0 or self.complaints >= SPIKE_RATIO * self.baseline

    def as_dict(self) -> Dict[str, object]:
        return {
            "total": self.total,
            "complaints": self.complaints,
            "baseline": round(self.baseline, 1) if self.has_baseline else None,
            "baseline_weeks": self.baseline_weeks,
            "spike": self.is_spike,
        }


def _is_complaint(rating: Optional[int], max_rating: int) -> bool:
    return rating is not None and rating <= max_rating


def week_of(review) -> Optional[str]:
    """ISO week of a review: stored, else derived from its date."""
    if review.iso_week:
        return review.iso_week
    try:
        y, w, _ = datetime.fromisoformat(str(review.review_date)[:10]).isocalendar()
    except (TypeError, ValueError):
        return None
    return f"{y}-W{w:02d}"


def scope_to_week(theme: ThemeRecord, storage: Storage, iso_week: str) -> ThemeRecord:
    """The same theme, limited to members reviewed in `iso_week`."""
    ids = [r.review_id for r in storage.get_reviews_by_ids(theme.member_review_ids) if week_of(r) == iso_week]
    return replace(theme, member_review_ids=ids, member_count=len(ids))


def rank_by_pain(
    themes: List[ThemeRecord],
    storage: Storage,
    exclude: Sequence[str] = (),
    complaint_max_rating: int = 3,
    k: int = 3,
    iso_week: Optional[str] = None,
) -> List[Tuple[ThemeRecord, ThemeStats]]:
    """Top-k themes by number of complaint reviews (ties: total volume, then label).

    With `iso_week`, counts are that week's reviews only, and each theme gets a
    baseline: its average complaints per week over the earlier weeks of the
    window that have any reviews. Without it, counts span the whole window.

    Residual buckets and labels in `exclude` (sentiment-only buckets such as
    "Overall Satisfaction", which name no product area) are never ranked.
    """
    skip = RESIDUAL_LABELS | set(exclude)
    members = {t.theme_id: storage.get_reviews_by_ids(t.member_review_ids) for t in themes}
    # Baseline weeks: earlier weeks with complete collection, counted across every
    # bucket (residual included). A gap in collection is not a week of zero complaints.
    play_per_week: Dict[str, int] = {}
    for revs in members.values():
        for r in revs:
            w = week_of(r)
            if w and iso_week and w < iso_week and str(r.source).startswith("play_store"):
                play_per_week[w] = play_per_week.get(w, 0) + 1
    earlier_weeks = sorted(w for w, n in play_per_week.items() if n >= MIN_PLAY_REVIEWS_PER_WEEK)
    scored = []
    for theme in themes:
        if theme.label in skip:
            continue
        reviews = members[theme.theme_id]
        if iso_week:
            this_week = [r for r in reviews if week_of(r) == iso_week]
            if not this_week:
                continue
            before = sum(1 for r in reviews if week_of(r) in earlier_weeks
                         and _is_complaint(r.rating, complaint_max_rating))
            stats = ThemeStats(
                total=len(this_week),
                complaints=sum(1 for r in this_week if _is_complaint(r.rating, complaint_max_rating)),
                baseline=before / len(earlier_weeks) if earlier_weeks else None,
                baseline_weeks=len(earlier_weeks),
            )
        else:
            complaints = sum(1 for r in reviews if _is_complaint(r.rating, complaint_max_rating))
            stats = ThemeStats(total=theme.member_count, complaints=complaints)
        scored.append((theme, stats))
    scored.sort(key=lambda ts: (-ts[1].complaints, -ts[1].total, ts[0].label))
    top, rest = scored[:k], scored[k:]
    # A spike outside the top k is the week's real news: it takes the last
    # non-spike slot, so the pulse never buries an unusual rise.
    for cand in (ts for ts in rest if ts[1].is_spike):
        slots = [i for i, ts in enumerate(top) if not ts[1].is_spike]
        if not slots:
            break
        top[slots[-1]] = cand
    return top


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _readable_excerpt(text: str, max_length: int) -> str:
    """Whole leading sentences up to max_length; a verbatim prefix of `text`
    (minus leading symbols), so it still passes validate_quote_substring."""
    text = re.sub(r"^[^\w\"'(]+", "", text.strip())
    if len(text) <= max_length:
        return text
    cut = 0
    for m in _SENTENCE_END.finditer(text):
        if m.start() > max_length:
            break
        cut = m.start()
    if cut >= 40:
        return text[:cut]
    idx = text.rfind(" ", 0, max_length)
    return text[: idx if idx > 0 else max_length] + "..."


_ENGLISH_COMMON = frozenset(
    "the a an and or but to of in on for with is are was were be been it this that my i you "
    "we they not no very app money after when have has had can cannot can't don't do does "
    "your their there what which from at by so if all any just also too even".split()
)
# Romanised Hindi function words. Two or more of them mark a review as Hinglish,
# which reads poorly as a quote for an English-language report.
_HINGLISH = frozenset(
    "hai hain ho tha thi the yeh ye woh wo mera mere meri mujhe hum aap kya kyu kyun nahi "
    "nhi bhi aur ka ki ke ko se mein me par pe kar karo karna raha rahe gaya gayi hota "
    "bahut bohot sab koi kuch abhi saal paisa paise rupaye".split()
)
_WORD = re.compile(r"[A-Za-z']+")


def _is_quotable(text: str) -> bool:
    """False for text that would read badly in front of a stakeholder:
    shouting (>40% capitals), a word repeated 3+ times in a row, or Hinglish."""
    words = _WORD.findall(text)
    if not words:
        return False
    letters = [c for c in text if c.isalpha()]
    if len(letters) >= 20 and sum(c.isupper() for c in letters) / len(letters) > 0.4:
        return False
    lower = [w.lower() for w in words]
    if any(lower[i] == lower[i + 1] == lower[i + 2] for i in range(len(lower) - 2)):
        return False
    hinglish = sum(w in _HINGLISH for w in lower)
    english = sum(w in _ENGLISH_COMMON for w in lower)
    # "me", "the", "par" are words in both; Hinglish must clearly outweigh English
    return not (hinglish >= 2 and hinglish >= english)


def _clarity(text: str) -> int:
    """0 = reads clearly, 1 = hard going. Clear complaints use ordinary English
    function words ("the", "and", "my"...) and few bare numbers or text-speak; a
    stakeholder should understand the quote without context."""
    words = [w.lower() for w in _WORD.findall(text)]
    if not words:
        return 1
    english = sum(w in _ENGLISH_COMMON for w in words) / len(words)
    numbers = len(re.findall(r"\d+(?:\.\d+)?", text)) / max(len(text.split()), 1)
    textspeak = sum(w in {"u", "ur", "pls", "plz", "r", "bcz", "coz", "sl", "tgt"} for w in words)
    return 0 if english >= 0.25 and numbers < 0.1 and textspeak == 0 else 1


def _quote_score(text: str) -> Tuple[int, int, int, int]:
    """Lower is better: quotable first, then clear, then 12-45 words, then closest to ~25 words."""
    n = len(text.split())
    in_range = 0 if 12 <= n <= 45 else 1
    return (0 if _is_quotable(text) else 1, _clarity(text), in_range, abs(n - 25))


def select_quotes(
    top_themes: List[ThemeRecord],
    storage: Storage,
    complaint_max_rating: int = 3,
    max_length: int = 220,
) -> List[str]:
    """One verbatim quote per theme: a short, readable complaint when there is one.

    Skips reviews with redaction markers (a quote reading "[REDACTED_NAME] ..."
    tells the reader nothing). Deterministic: ties broken by review_id.
    """
    quotes = []
    for theme in top_themes:
        reviews = [
            r for r in storage.get_reviews_by_ids(theme.member_review_ids)
            if r.text and r.text.strip() and "[REDACTED" not in r.text
        ]
        if not reviews:
            continue
        complaints = [r for r in reviews if _is_complaint(r.rating, complaint_max_rating)]
        pool = complaints or reviews
        best = min(pool, key=lambda r: (_quote_score(r.text), r.review_id))
        quotes.append(_readable_excerpt(best.text, max_length))
    return quotes


def complaint_snippets(
    top_themes: List[ThemeRecord],
    storage: Storage,
    complaint_max_rating: int = 3,
    per_theme: int = 5,
    max_words: int = 30,
) -> Dict[str, List[str]]:
    """Evidence for the LLM: the theme's most informative complaints, trimmed."""
    out: Dict[str, List[str]] = {}
    for theme in top_themes:
        reviews = [r for r in storage.get_reviews_by_ids(theme.member_review_ids) if r.text and r.text.strip()]
        complaints = [r for r in reviews if _is_complaint(r.rating, complaint_max_rating)] or reviews
        complaints.sort(key=lambda r: (_quote_score(r.text), r.review_id))
        snippets = []
        for r in complaints[:per_theme]:
            words = r.text.strip().split()
            snippets.append(" ".join(words[:max_words]) + ("..." if len(words) > max_words else ""))
        out[theme.label] = snippets
    return out
