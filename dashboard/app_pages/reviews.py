"""Reviews: the evidence behind every number. Filter by week, theme, rating or words."""
from datetime import datetime

import streamlit as st

from dashboard.config import UNTHEMED_LABELS
from dashboard.db import ReadOnlyDB
from dashboard.pulse_data import theme_table, week_range_label
from dashboard.ui import editable

RATINGS = {"Complaints (1–3★)": (1, 2, 3), "Praise (4–5★)": (4, 5), "All ratings": (1, 2, 3, 4, 5)}
PAGE = 25
SOURCE = {"play_store_in": "Play Store", "app_store_in": "App Store"}


def _fetch(db: ReadOnlyDB, iso_week, theme, ratings, words, limit):
    where = ["r.source IN ('app_store_in', 'play_store_in')", "r.text IS NOT NULL", "r.text != ''",
             f"r.rating IN ({','.join('?' * len(ratings))})"]
    params = list(ratings)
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
                     tw.label AS theme
              FROM reviews r {join}
              WHERE {' AND '.join(where)}
              ORDER BY r.review_date DESC LIMIT ?"""
    return [dict(x) for x in db.query(sql, params + [limit + 1])]


def render(db: ReadOnlyDB, iso_week: str):
    st.title("Reviews")
    st.markdown('<p class="muted">The reviews behind every number. Quotes are word for word; '
                'names and account numbers were removed before storage.</p>', unsafe_allow_html=True)

    ss = st.session_state
    themes = [r["theme"] for r in theme_table(db, iso_week)]
    theme_opts = ["All themes"] + themes + ["No theme"]
    pre = ss.pop("reviews_theme", None)
    if pre:
        ss["rv_theme"] = pre if pre in theme_opts else "All themes"
        ss["rv_scope"] = "This week"
        ss["rv_rating"] = ss.pop("reviews_rating", "Complaints (1–3★)")
        ss.pop("reviews_scope", None)

    c1, c2, c3 = st.columns([1.1, 1.4, 1.2])
    scope = c1.segmented_control("When", ["This week", "All weeks"], key="rv_scope", default="This week")
    theme = c2.selectbox("Theme", theme_opts, key="rv_theme")
    rating = c3.selectbox("Rating", list(RATINGS), key="rv_rating")
    words = st.text_input("Search words", key="rv_words", placeholder="e.g. otp, withdrawal, crash",
                          label_visibility="collapsed")

    sig = (scope, theme, rating, words.strip(), iso_week)
    if ss.get("rv_sig") != sig:  # new filters start from the first page again
        ss["rv_sig"], ss["rv_limit"] = sig, PAGE
    limit = ss["rv_limit"]
    rows = _fetch(db, iso_week if scope != "All weeks" else None,
                  None if theme == "All themes" else theme, RATINGS[rating], words.strip(), limit)
    more = len(rows) > limit
    rows = rows[:limit]
    where = week_range_label(iso_week) if scope != "All weeks" else "all weeks"
    st.caption(f"{'Showing the newest ' + str(len(rows)) if more else len(rows)} reviews · {where}"
               f"{' · ' + theme if theme != 'All themes' else ''} · {rating.lower()}")

    for r in rows:
        with st.container(border=True):
            stars = "★" * (r["rating"] or 0) + "☆" * (5 - (r["rating"] or 0))
            when = datetime.fromisoformat(str(r["review_date"])[:10]).strftime("%-d %b %Y") if r["review_date"] else ""
            meta = " · ".join(x for x in [r.get("theme") if r.get("theme") not in UNTHEMED_LABELS else "No theme",
                                         SOURCE.get(r["source"], r["source"]), when] if x)
            st.markdown(f'<span style="color:#d9a400;letter-spacing:1px">{stars}</span> '
                        f'<span class="muted">{meta}</span>', unsafe_allow_html=True)
            st.write(r["text"])
            if editable():
                _basket_button(r)
    if more and st.button("Show more", type="secondary"):
        ss["rv_limit"] = limit + PAGE
        st.rerun()
    if not rows:
        st.info("No reviews match. Try another theme, rating or week.", icon=":material/search_off:")

    if editable():
        _basket_sidebar(db)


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
