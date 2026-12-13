import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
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


# --- Selection ---------------------------------------------------------------
# The pulse's top 3 are the themes users talked about most this week (the brief's
# definition), each with its praise and complaints, and the biggest complaint theme
# and any spike are always included (rank_by_volume). rank_by_pain is the earlier
# complaints-first rule, kept for comparison. Generic sentiment buckets ("Overall
# Satisfaction") are never a top theme. Recorded in docs/product-decisions.md.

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
    praise: int = 0   # the target week's 4-5 star reviews in this theme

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
            "praise": self.praise,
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


def theme_week_stats(
    themes: List[ThemeRecord],
    storage: Storage,
    exclude: Sequence[str] = (),
    complaint_max_rating: int = 3,
    iso_week: Optional[str] = None,
) -> List[Tuple[ThemeRecord, ThemeStats]]:
    """Per-theme counts for the target week, each with its usual-week baseline.

    With `iso_week`, counts are that week's reviews only, and each theme gets a
    baseline: its average complaints per week over the earlier weeks of the
    window with complete collection. Without it, counts span the whole window.
    Residual buckets and labels in `exclude` are left out; so are themes with no
    reviews in the target week.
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
    out = []
    for theme in themes:
        if theme.label in skip:
            continue
        reviews = members[theme.theme_id]
        if iso_week:
            reviews_now = [r for r in reviews if week_of(r) == iso_week]
            if not reviews_now:
                continue
            before = sum(1 for r in reviews if week_of(r) in earlier_weeks
                         and _is_complaint(r.rating, complaint_max_rating))
            baseline = before / len(earlier_weeks) if earlier_weeks else None
        else:
            reviews_now, baseline = reviews, None
        out.append((theme, ThemeStats(
            total=len(reviews_now),
            complaints=sum(1 for r in reviews_now if _is_complaint(r.rating, complaint_max_rating)),
            baseline=baseline,
            baseline_weeks=len(earlier_weeks) if iso_week else 0,
            praise=sum(1 for r in reviews_now if r.rating is not None and r.rating > complaint_max_rating),
        )))
    return out


def _promote(top, rest, must):
    """Put candidates from `rest` matching `must` into the top list, each replacing
    the last slot that doesn't itself match `must`."""
    for cand in (ts for ts in rest if must(ts)):
        slots = [i for i, ts in enumerate(top) if not must(ts)]
        if not slots:
            break
        top[slots[-1]] = cand
    return top


def rank_by_pain(
    themes: List[ThemeRecord],
    storage: Storage,
    exclude: Sequence[str] = (),
    complaint_max_rating: int = 3,
    k: int = 3,
    iso_week: Optional[str] = None,
) -> List[Tuple[ThemeRecord, ThemeStats]]:
    """Top-k themes by number of complaint reviews (ties: total volume, then label).
    A spike outside the top k takes the last non-spike slot."""
    scored = theme_week_stats(themes, storage, exclude, complaint_max_rating, iso_week)
    scored.sort(key=lambda ts: (-ts[1].complaints, -ts[1].total, ts[0].label))
    return _promote(scored[:k], scored[k:], lambda ts: ts[1].is_spike)


def rank_by_volume(
    themes: List[ThemeRecord],
    storage: Storage,
    exclude: Sequence[str] = (),
    complaint_max_rating: int = 3,
    k: int = 3,
    iso_week: Optional[str] = None,
) -> List[Tuple[ThemeRecord, ThemeStats]]:
    """Top-k themes by what users talk about most: this week's reviews (ties:
    complaints, then label). The brief's definition of top themes.

    Two kinds of theme are always kept, because missing them would bury the
    week's real news: the theme with the most complaints (the biggest pain), and
    any spike. Each takes the lowest slot not already holding one of them.
    Sentiment-only buckets such as "Overall Satisfaction" go in `exclude`: they
    name no product area, so the pulse reports them as overall mood instead.
    """
    scored = theme_week_stats(themes, storage, exclude, complaint_max_rating, iso_week)
    if not scored:
        return []
    biggest_pain = max(scored, key=lambda ts: (ts[1].complaints, ts[1].total, ts[0].label))[0].theme_id
    scored.sort(key=lambda ts: (-ts[1].total, -ts[1].complaints, ts[0].label))
    keep = lambda ts: ts[1].is_spike or (ts[0].theme_id == biggest_pain and ts[1].complaints > 0)  # noqa: E731
    top = _promote(scored[:k], scored[k:], keep)
    return sorted(top, key=lambda ts: (-ts[1].total, -ts[1].complaints, ts[0].label))


def biggest_pain(ranked: List[Tuple[ThemeRecord, ThemeStats]]) -> Optional[str]:
    """Label of the theme with the most complaints among `ranked`, if any has complaints."""
    if not ranked:
        return None
    t, s = max(ranked, key=lambda ts: (ts[1].complaints, ts[1].total, ts[0].label))
    return t.label if s.complaints else None


@dataclass
class WeekMood:
    """How the whole week felt, across every review (themed or not)."""
    total: int
    avg_rating: Optional[float]
    complaints: int
    praise: int
    prev_complaint_share: Optional[float] = None  # last week, if it had enough reviews
    usual_complaint_share: Optional[float] = None  # earlier complete weeks of the window
    usual_weeks: int = 0

    @property
    def complaint_share(self) -> float:
        return self.complaints / self.total if self.total else 0.0

    @property
    def praise_share(self) -> float:
        return self.praise / self.total if self.total else 0.0

    def as_dict(self) -> Dict[str, object]:
        return {
            "total": self.total,
            "avg_rating": round(self.avg_rating, 2) if self.avg_rating is not None else None,
            "complaints": self.complaints,
            "praise": self.praise,
            "prev_complaint_share": round(self.prev_complaint_share, 3) if self.prev_complaint_share is not None else None,
            "usual_complaint_share": (round(self.usual_complaint_share, 3)
                                      if self.usual_complaint_share is not None else None),
            "usual_weeks": self.usual_weeks,
            "status": self.status,
        }

    @property
    def status(self) -> str:
        """'usual' | 'above' | 'below' | 'no_baseline'. Above or below only when the
        gap from the usual share is more than chance would explain at this week's
        review count (about 2 standard errors; ~7 points at 175 reviews)."""
        u = self.usual_complaint_share
        if u is None or self.usual_weeks < MIN_BASELINE_WEEKS or not self.total:
            return "no_baseline"
        se = (u * (1 - u) / self.total) ** 0.5
        gap = self.complaint_share - u
        if abs(gap) <= 2 * se:
            return "usual"
        return "above" if gap > 0 else "below"


def _previous_week(iso_week: str) -> str:
    y, w = iso_week.split("-W")
    monday = datetime.fromisocalendar(int(y), int(w), 1)
    py, pw, _ = (monday - timedelta(days=7)).isocalendar()
    return f"{py}-W{pw:02d}"


def week_mood(
    themes: List[ThemeRecord], storage: Storage, iso_week: str, complaint_max_rating: int = 3,
) -> WeekMood:
    """Mood of every review in `iso_week` and the share of complaints the week before."""
    ids = sorted({i for t in themes for i in t.member_review_ids})
    reviews = storage.get_reviews_by_ids(ids)
    by_week: Dict[str, list] = {}
    for r in reviews:
        by_week.setdefault(week_of(r), []).append(r)

    def counts(rs):
        rated = [r.rating for r in rs if r.rating is not None]
        return (len(rs), sum(rated) / len(rated) if rated else None,
                sum(1 for x in rated if x <= complaint_max_rating), sum(1 for x in rated if x > complaint_max_rating))

    total, avg, comp, praise = counts(by_week.get(iso_week, []))
    prev = by_week.get(_previous_week(iso_week), [])
    prev_share = None
    if len(prev) >= MIN_PLAY_REVIEWS_PER_WEEK:
        n, _, c, _ = counts(prev)
        prev_share = c / n
    # Usual: all complaints / all rated reviews over earlier weeks with complete Play Store collection
    earlier = [w for w, rs in by_week.items() if w and w < iso_week
               and sum(str(r.source).startswith("play_store") for r in rs) >= MIN_PLAY_REVIEWS_PER_WEEK]
    rated = [r.rating for w in earlier for r in by_week[w] if r.rating is not None]
    usual = sum(1 for x in rated if x <= complaint_max_rating) / len(rated) if rated else None
    return WeekMood(total, avg, comp, praise, prev_share, usual, len(earlier))


_QUESTION = re.compile(
    r"\?|\b(how (?:do|can|to)|why (?:is|does|can|do)|where is|unable to (?:find|understand)|"
    r"not able to (?:find|understand)|confus\w*|no option|is there (?:a|any) way)\b", re.I)


def voice_snippets(
    themes: List[ThemeRecord],
    storage: Storage,
    iso_week: str,
    complaint_max_rating: int = 3,
    per_kind: int = 5,
    max_words: int = 30,
) -> Dict[str, List[str]]:
    """This week's clearest praise and clearest questions or confusion, for the
    pulse's "What users are saying" lines (the Support audience)."""
    ids = sorted({i for t in themes for i in t.member_review_ids})
    reviews = [r for r in storage.get_reviews_by_ids(ids)
               if week_of(r) == iso_week and r.text and r.text.strip() and "[REDACTED" not in r.text]

    def best(rs):
        rs = sorted(rs, key=lambda r: (_quote_score(r.text), r.review_id))[:per_kind]
        out = []
        for r in rs:
            words = r.text.strip().split()
            out.append(" ".join(words[:max_words]) + ("..." if len(words) > max_words else ""))
        return out

    praise = [r for r in reviews if r.rating is not None and r.rating > complaint_max_rating
              and len(r.text.split()) >= 6]
    questions = [r for r in reviews if _QUESTION.search(r.text)]
    return {"praise": best(praise), "questions": best(questions)}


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
    shouting (>40% capitals), a word repeated 3+ times in a row, Hinglish, or
    mostly non-Latin script (the readers can't check what it says)."""
    words = _WORD.findall(text)
    if not words:
        return False
    letters = [c for c in text if c.isalpha()]
    if letters and sum(not c.isascii() for c in letters) / len(letters) > 0.2:
        return False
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
    max_length: int = 140,
) -> List[str]:
    """One verbatim quote per theme, in the theme's dominant mood: a praise quote
    when most of its rated reviews are 4-5 stars, otherwise a complaint.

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
        praise = [r for r in reviews if r.rating is not None and r.rating > complaint_max_rating]
        is_praise = len(praise) > len(complaints) and bool(praise)
        pool = (praise if is_praise else complaints) or reviews

        def key(r):
            quotable, clear, in_range, dist = _quote_score(r.text)
            # A quote cut to fit loses its point, so whole quotes come first; and a
            # praise quote that asks a question ("Can we trust...?") isn't praise
            whole = 0 if len(r.text.strip()) <= max_length else 1
            asks = 1 if is_praise and "?" in r.text else 0
            return (quotable, clear, asks, whole, in_range, dist, r.review_id)

        best = min(pool, key=key)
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


def complaint_pool(
    themes: List[ThemeRecord],
    storage: Storage,
    iso_week: str,
    exclude: Sequence[str] = (),
    complaint_max_rating: int = 3,
    limit: int = 150,
) -> List[Tuple[object, str]]:
    """This week's complaints that name a part of the product, with their theme:
    the material pain points are found in. Residual and sentiment-only buckets are
    left out ("worst app" is not a problem anyone can fix). Clearest first."""
    skip = RESIDUAL_LABELS | set(exclude)
    pool = []
    for t in themes:
        if t.label in skip:
            continue
        for r in storage.get_reviews_by_ids(t.member_review_ids):
            if (week_of(r) == iso_week and _is_complaint(r.rating, complaint_max_rating)
                    and r.text and r.text.strip() and "[REDACTED" not in r.text):
                pool.append((r, t.label))
    pool.sort(key=lambda rt: (_quote_score(rt[0].text), rt[0].review_id))
    return pool[:limit]


def pain_quote(reviews: list, max_length: int = 140) -> str:
    """A verbatim excerpt of the clearest review describing a pain point."""
    usable = [r for r in reviews if r.text and r.text.strip() and "[REDACTED" not in r.text]
    if not usable:
        return ""
    best = min(usable, key=lambda r: (_quote_score(r.text), r.review_id))
    return _readable_excerpt(best.text, max_length)


# --- "what's different about this week" ---------------------------------------

_STOP = {"the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "is", "are", "not", "no", "with", "too",
         "after", "during", "when", "while", "can't", "cannot", "users", "user", "app"}


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in _STOP and len(w) > 2}


def same_problem(a: str, b: str, threshold: float = 0.34) -> bool:
    """Two pain-point names describe the same problem (word overlap, Jaccard)."""
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= threshold


def previous_pain_points(storage: Storage, iso_week: str, weeks: int = 8) -> Dict[str, List[dict]]:
    """Each earlier week's pain points (from its newest completed run), newest week first."""
    import json
    with storage._get_connection() as conn:
        rows = conn.execute(
            """SELECT r.iso_week, a.content FROM runs r JOIN artifacts a ON a.run_id = r.run_id
               WHERE a.artifact_type = 'pain_points' AND r.status = 'completed' AND r.stage = 'done'
                 AND r.iso_week < ? ORDER BY r.iso_week DESC, r.timestamp DESC""", (iso_week,)).fetchall()
    out: Dict[str, List[dict]] = {}
    for w, content in rows:
        if w in out:
            continue  # an older run of a week already seen
        if len(out) >= weeks:
            break
        try:
            out[w] = json.loads(content) or []
        except (TypeError, ValueError):
            out[w] = []
    return out


def previous_headlines(storage: Storage, iso_week: str, weeks: int = 4) -> List[str]:
    """The headline sentence of each earlier week's newest completed pulse, so a
    problem a past headline already led with (e.g. as a spike) isn't called new."""
    with storage._get_connection() as conn:
        rows = conn.execute(
            """SELECT r.iso_week, a.content FROM runs r JOIN artifacts a ON a.run_id = r.run_id
               WHERE a.artifact_type = 'markdown_note' AND r.status = 'completed' AND r.stage = 'done'
                 AND r.iso_week < ? ORDER BY r.iso_week DESC, r.timestamp DESC""", (iso_week,)).fetchall()
    seen, out = set(), []
    for w, md in rows:
        if w in seen:
            continue
        seen.add(w)
        lines = (md or "").splitlines()
        # The headline follows the bold numbers line under "## This week"
        for i, line in enumerate(lines):
            if line.startswith("**") and i + 1 < len(lines) and lines[i + 1].strip():
                out.append(lines[i + 1].strip())
                break
        if len(seen) >= weeks:
            break
    return out


@dataclass
class WhatsNew:
    kind: str            # "spike" | "new_problem" | "persistent" | "nothing"
    subject: str = ""    # the theme or the problem
    detail: str = ""     # numbers the sentence may use
    evidence: List[str] = field(default_factory=list)  # excerpts for the LLM


def whats_new(stats: Dict[str, dict], pains: list, previous: Dict[str, List[dict]],
              recent_weeks: int = 4, judge=None, headlines: Sequence[str] = ()) -> WhatsNew:
    """The one thing that is different about this week, decided by code:
    1. a theme whose complaints spiked beyond its usual week;
    2. else a pain point that wasn't one in the previous `recent_weeks` weeks;
    3. else the problem flagged in the most of the previous weeks (persistent).
    `judge(this_week, recent)` decides which of this week's problem names is new
    (an index, or -1); problem names are reworded every week, so word overlap
    alone can't. Without a judge, a word-and-theme heuristic stands in."""
    spikes = [(t, s) for t, s in stats.items() if s.get("spike")]
    if spikes:
        t, s = max(spikes, key=lambda x: x[1]["complaints"] / max(x[1].get("baseline") or 1, 1))
        base = s.get("baseline")
        detail = (f"{s['complaints']} complaints this week against a usual ~{base:.0f}" if base
                  else f"{s['complaints']} complaints this week")
        return WhatsNew("spike", t, detail)
    recent_weeks_list = list(previous)[:recent_weeks]
    recent = [p for w in recent_weeks_list for p in previous[w]]
    if judge is not None and previous and pains:
        idx = judge([p.problem for p in pains], [q.get("problem", "") for q in recent] + list(headlines))
        if idx is not None and 0 <= idx < len(pains):
            p = pains[idx]
            return WhatsNew("new_problem", p.problem, f"{len(p.review_ids)} reviews, theme {p.theme}")
        if idx is not None:
            pains = []  # judged: nothing new (None means the check failed: use the heuristic)
    for p in pains:
        # New only if no recent pain point reads like it AND its theme was rarely a
        # pain point lately: problem names get reworded every week ("support slow"
        # / "no response from support"), themes don't
        theme_weeks = sum(any(q.get("theme") == p.theme for q in previous[w]) for w in recent_weeks_list)
        if previous and theme_weeks <= 1 and not any(same_problem(p.problem, q.get("problem", "")) for q in recent):
            return WhatsNew("new_problem", p.problem, f"{len(p.review_ids)} reviews, theme {p.theme}")
    if previous:
        counts: Dict[str, int] = {}
        for w, ps in previous.items():
            for theme in {q.get("theme") for q in ps if q.get("theme")}:
                counts[theme] = counts.get(theme, 0) + 1
        if counts:
            theme = max(counts, key=counts.get)
            return WhatsNew("persistent", theme,
                            f"a top pain point in {counts[theme]} of the previous {len(previous)} weeks")
    return WhatsNew("nothing")
