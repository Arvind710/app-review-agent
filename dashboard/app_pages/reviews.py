"""Reviews: what users actually said. Filter by week, theme, mood, app version or words.

Other pages open it pre-filtered by setting session keys (see nav.go):
reviews_theme, reviews_kind, reviews_scope ("week" | "all"), reviews_version, reviews_words,
and reviews_ids + reviews_ids_label to show exactly the reviews behind a pain point."""
from datetime import datetime

import streamlit as st

from dashboard.config import UNTHEMED_LABELS
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import theme_table, week_range_label
from dashboard.ui import editable

RATINGS = {"All reviews": (1, 2, 3, 4, 5), "Complaints (1–3★)": (1, 2, 3), "Praise (4–5★)": (4, 5),
           "Questions and confusion": (1, 2, 3, 4, 5)}
# Same cues as the pipeline's question finder (summarize/select.py _QUESTION), in SQL
QUESTION_CUES = ["%?%", "%how do%", "%how can%", "%how to%", "%why is%", "%why does%", "%why can%",
                 "%where is%", "%unable to find%", "%unable to understand%", "%not able to find%",
                 "%confus%", "%no option%", "%is there a way%", "%is there any way%"]
PAGE = 25
SOURCE = {"play_store_in": "Play Store", "app_store_in": "App Store"}


def _fetch(db: ReadOnlyDB, iso_week, theme, kind, words, limit, version=None, ids=None):
    if ids:  # a pain point's own reviews, nothing else
        q = ",".join("?" * len(ids))
        rows = db.query(f"""SELECT DISTINCT r.review_id, r.rating, r.text, r.review_date, r.iso_week, r.source,
                                   r.app_version, tw.label AS theme
                            FROM reviews r LEFT JOIN v_theme_week tw ON tw.review_id = r.review_id
                            WHERE r.review_id IN ({q}) ORDER BY r.review_date DESC""", list(ids))
        seen, out = set(), []
        for x in rows:
            if x["review_id"] not in seen:
                seen.add(x["review_id"])
                out.append(dict(x))
        return out
    ratings = RATINGS[kind]
    where = ["r.source IN ('app_store_in', 'play_store_in')", "r.text IS NOT NULL", "r.text != ''",
             f"r.rating IN ({','.join('?' * len(ratings))})"]
    params = list(ratings)
    if kind == "Questions and confusion":
        where.append("(" + " OR ".join("lower(r.text) LIKE ?" for _ in QUESTION_CUES) + ")")
        params += QUESTION_CUES
    if version:
        where.append("r.app_version = ?")
        params.append(version)
    if iso_week:
        where.append("r.iso_week = ?")
        params.append(iso_week)
    if theme == "No theme":
        labels = list(UNTHEMED_LABELS)
        where.append(f"tw.label IN ({','.join('?' * len(labels))})")
        params += labels
    elif theme:
        where.append("tw.label = ?")
        params.append(theme)
    join = "JOIN v_theme_week tw ON tw.review_id = r.review_id" if theme else \
           "LEFT JOIN v_theme_week tw ON tw.review_id = r.review_id"
    if words:
        where.append("r.rowid IN (SELECT rowid FROM reviews_fts WHERE reviews_fts MATCH ?)")
        # Plain words, each as a prefix: "otp fail" finds "OTP failed"
        params.append(" ".join(f'"{w}"*' for w in words.replace('"', " ").split()))
    sql = f"""SELECT DISTINCT r.review_id, r.rating, r.text, r.review_date, r.iso_week, r.source,
                     r.app_version, tw.label AS theme
              FROM reviews r {join}
              WHERE {' AND '.join(where)}
              ORDER BY r.review_date DESC LIMIT ?"""
    return [dict(x) for x in db.query(sql, params + [limit + 1])]


def _versions(db: ReadOnlyDB) -> list:
    rows = db.query("""SELECT app_version AS v, COUNT(*) AS n FROM reviews
                       WHERE app_version IS NOT NULL AND app_version != '' GROUP BY app_version
                       HAVING n >= 30""")
    key = lambda v: [int(x) if x.isdigit() else 0 for x in v.split(".")]  # noqa: E731
    return sorted((r["v"] for r in rows), key=key, reverse=True)


def render(db: ReadOnlyDB, iso_week: str):
    st.title("Reviews")
    st.markdown('<p class="muted">What users actually said. Every review is word for word; '
                'names and account numbers were removed before storage.</p>', unsafe_allow_html=True)

    ss = st.session_state
    themes = [r["theme"] for r in theme_table(db, iso_week)]
    theme_opts = ["All themes"] + themes + ["No theme"]
    version_opts = ["All versions"] + _versions(db)
    # Another page sent the reader here with filters: apply them once
    if any(k in ss for k in ("reviews_theme", "reviews_kind", "reviews_scope", "reviews_version", "reviews_words")):
        ss.pop("reviews_ids", None)
        t = ss.pop("reviews_theme", None)
        ss["rv_theme"] = t if t in theme_opts else "All themes"
        ss["rv_rating"] = ss.pop("reviews_kind", "All reviews")
        ss["rv_scope"] = "All weeks" if ss.pop("reviews_scope", "week") == "all" else "This week"
        v = ss.pop("reviews_version", None)
        ss["rv_version"] = v if v in version_opts else "All versions"
        ss["rv_words"] = ss.pop("reviews_words", "")

    if ss.get("reviews_ids"):
        ids, label = ss["reviews_ids"], ss.get("reviews_ids_label", "")
        st.markdown(f"**The {len(ids)} reviews behind: {label}**")
        if st.button("← Show all reviews instead", type="tertiary", key="rv_clear_ids"):
            ss.pop("reviews_ids", None)
            ss.pop("reviews_ids_label", None)
            st.rerun()
        for r in _fetch(db, None, None, "All reviews", "", 0, ids=ids):
            _card(r)
        return

    c1, c2, c3, c4 = st.columns([1.1, 1.3, 1.3, 1.0])
    scope = c1.segmented_control("When", ["This week", "All weeks"], key="rv_scope", default="This week")
    theme = c2.selectbox("Theme", theme_opts, key="rv_theme")
    kind = c3.selectbox("Show", list(RATINGS), key="rv_rating",
                        help="Questions and confusion: reviews that ask something or say they can't find "
                             "or understand something. Useful for support replies and help articles.")
    version = c4.selectbox("App version", version_opts, key="rv_version",
                           help="Only versions with at least 30 reviews are listed.")
    words = st.text_input("Search words", key="rv_words", placeholder="Search words, e.g. otp, withdrawal, crash",
                          label_visibility="collapsed")

    sig = (scope, theme, kind, version, words.strip(), iso_week)
    if ss.get("rv_sig") != sig:  # new filters start from the first page again
        ss["rv_sig"], ss["rv_limit"] = sig, PAGE
    limit = ss["rv_limit"]
    rows = _fetch(db, iso_week if scope != "All weeks" else None,
                  None if theme == "All themes" else theme, kind, words.strip(), limit,
                  None if version == "All versions" else version)
    more = len(rows) > limit
    rows = rows[:limit]
    where = week_range_label(iso_week) if scope != "All weeks" else "all weeks"
    parts = [where] + ([theme] if theme != "All themes" else []) + [kind.lower()] + \
            ([f"version {version}"] if version != "All versions" else [])
    st.caption(f"{'Showing the newest ' + str(len(rows)) if more else len(rows)} reviews · " + " · ".join(parts))

    for r in rows:
        _card(r)
    if more and st.button("Show more", type="secondary"):
        ss["rv_limit"] = limit + PAGE
        st.rerun()
    if not rows:
        st.info("No reviews match. Try another theme, version or week, or set When to All weeks.",
                icon=":material/search_off:")

    if editable():
        _basket_sidebar(db)


def _card(r):
    with st.container(border=True):
        stars = "★" * (r["rating"] or 0) + "☆" * (5 - (r["rating"] or 0))
        when = datetime.fromisoformat(str(r["review_date"])[:10]).strftime("%-d %b %Y") if r["review_date"] else ""
        meta = " · ".join(x for x in [r.get("theme") if r.get("theme") not in UNTHEMED_LABELS else "No theme",
                                     SOURCE.get(r["source"], r["source"]), when,
                                     f"v{r['app_version']}" if r.get("app_version") else ""] if x)
        st.markdown(f'<span style="color:#d9a400;letter-spacing:1px">{stars}</span> '
                    f'<span class="muted">{meta}</span>', unsafe_allow_html=True)
        st.write(r["text"])
        if editable():
            _basket_button(r)


# --- private copy only: collect quotes and export them through the MCP server ---

def _basket_button(r):
    basket = st.session_state.setdefault("quote_basket", [])
    if r["review_id"] in {q["review_id"] for q in basket}:
        st.caption("In basket")
    elif st.button("Add to quote basket", key=f"add_{r['review_id']}", type="tertiary"):
        basket.append({"review_id": r["review_id"], "text": r["text"], "rating": r["rating"],
                       "theme": r.get("theme") or "No theme"})
        st.rerun()


def _basket_sidebar(db):
    from dashboard.exports import ExportError, QuoteValidationError, draft_email, export_to_docs
    basket = st.session_state.setdefault("quote_basket", [])
    st.sidebar.markdown("**Quote basket**")
    if not basket:
        st.sidebar.caption("Empty. Add quotes from the reviews.")
        return
    for i, q in enumerate(basket):
        st.sidebar.caption(f"{i + 1}. {q['text'][:60]}…")
    if st.sidebar.button("Export to the pulse Doc", icon=":material/description:"):
        try:
            export_to_docs(basket, "", db)
            st.sidebar.success("Exported.")
            st.session_state["quote_basket"] = []
        except (QuoteValidationError, ExportError) as e:
            st.sidebar.error(str(e))
    if st.sidebar.button("Create Gmail draft", icon=":material/drafts:"):
        try:
            draft_email(basket, "", db)
            st.sidebar.success("Draft created. Review and send it from Gmail.")
        except (QuoteValidationError, ExportError) as e:
            st.sidebar.error(str(e))
