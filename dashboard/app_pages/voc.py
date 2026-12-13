import streamlit as st

from dashboard.db import ReadOnlyDB
from dashboard.exports import export_to_docs, draft_email, ExportError, QuoteValidationError


def _run_search(db: ReadOnlyDB, query: str, rating_filter: list) -> list[dict]:
    sql = """
    SELECT r.review_id, r.rating, r.title, r.text, r.iso_week, r.source,
           (SELECT tw.label FROM v_theme_week tw WHERE tw.review_id = r.review_id LIMIT 1) AS theme
    FROM reviews_fts fts
    JOIN reviews r ON fts.rowid = r.rowid
    WHERE reviews_fts MATCH ?
    """
    params = [query]
    if rating_filter:
        sql += f" AND r.rating IN ({','.join(['?'] * len(rating_filter))})"
        params.extend(rating_filter)
    sql += " LIMIT 100"
    return [dict(r) for r in db.query(sql, params)]


def _recent_reviews(db: ReadOnlyDB, rating_filter: list, limit: int = 50) -> list[dict]:
    sql = """
    SELECT r.review_id, r.rating, r.title, r.text, r.iso_week, r.source,
           (SELECT tw.label FROM v_theme_week tw WHERE tw.review_id = r.review_id LIMIT 1) AS theme
    FROM reviews r
    WHERE r.text IS NOT NULL AND r.text != ''
    """
    params = []
    if rating_filter:
        sql += f" AND r.rating IN ({','.join(['?'] * len(rating_filter))})"
        params.extend(rating_filter)
    sql += " ORDER BY r.review_date DESC, r.created_at DESC LIMIT ?"
    params.append(limit)
    return [dict(r) for r in db.query(sql, params)]


def render(db: ReadOnlyDB, iso_week: str):
    st.header("Voice of customer")

    st.session_state.setdefault("quote_basket", [])
    st.session_state.setdefault("voc_results", [])

    # Search and filters — results are kept in session state so they survive
    # reruns (e.g. clicking "Add to basket").
    st.subheader("Search reviews")
    with st.form("voc_search"):
        col_q, col_rating = st.columns([3, 1])
        query = col_q.text_input("Search query (FTS5 syntax supported)")
        rating_filter = col_rating.multiselect("Rating", [1, 2, 3, 4, 5])
        submitted = st.form_submit_button("Search")

    if submitted:
        if query:
            try:
                st.session_state.voc_results = _run_search(db, query, rating_filter)
                if not st.session_state.voc_results:
                    st.info("No reviews found.")
            except Exception as e:
                st.session_state.voc_results = []
                st.error(f"Search error: {e}")
        else:
            # Empty query = browse mode: clear old results so the recent
            # listing below picks up the rating filter.
            st.session_state.voc_results = []

    results = st.session_state.voc_results
    if results:
        st.caption(f"{len(results)} search results")
    else:
        results = _recent_reviews(db, rating_filter)
        st.caption("Most recent reviews — use the search above to narrow down.")

    basket_ids = {q["review_id"] for q in st.session_state.quote_basket}
    for idx, res in enumerate(results):
        with st.container(border=True):
            theme = res.get("theme") or "No theme"
            st.markdown(f"**{res['rating']}★ | {res['iso_week']} | {res['source']} | {theme}**")
            if res["title"]:
                st.write(f"*{res['title']}*")
            st.write(res["text"])

            if res["review_id"] in basket_ids:
                st.caption(":material/check: In basket")
            elif st.button("Add to basket", key=f"add_{res['review_id']}_{idx}"):
                st.session_state.quote_basket.append(
                    {
                        "review_id": res["review_id"],
                        "text": res["text"],
                        "rating": res["rating"],
                        "theme": res.get("theme") or "No theme",
                    }
                )
                st.rerun()

    # Quote basket
    st.sidebar.subheader("Quote basket")
    if st.session_state.quote_basket:
        for i, q in enumerate(st.session_state.quote_basket):
            col_txt, col_rm = st.sidebar.columns([5, 1])
            col_txt.write(f"{i + 1}. {q['text'][:50]}...")
            if col_rm.button(":material/close:", key=f"rm_{i}"):
                st.session_state.quote_basket.pop(i)
                st.rerun()

        doc_id = st.sidebar.text_input(
            "Google Doc ID", placeholder="Blank = configured default doc"
        )
        if st.sidebar.button("Export to Google Docs", icon=":material/description:"):
            try:
                with st.spinner("Exporting to Google Docs..."):
                    export_to_docs(st.session_state.quote_basket, doc_id, db)
                st.sidebar.success("Export successful!")
                st.session_state.quote_basket = []
            except QuoteValidationError as e:
                st.sidebar.error(f"Validation error: {e}")
            except ExportError as e:
                st.sidebar.error(f"Export error: {e}")
            except Exception as e:
                st.sidebar.error(f"Unexpected error: {e}")

        recipient = st.sidebar.text_input(
            "Email to", placeholder="Blank = configured recipient"
        )
        if st.sidebar.button("Create Gmail draft", icon=":material/drafts:"):
            try:
                with st.spinner("Creating Gmail draft..."):
                    draft_email(st.session_state.quote_basket, recipient, db)
                st.sidebar.success("Draft created — review and send from Gmail.")
            except QuoteValidationError as e:
                st.sidebar.error(f"Validation error: {e}")
            except ExportError as e:
                st.sidebar.error(f"Draft error: {e}")
            except Exception as e:
                st.sidebar.error(f"Unexpected error: {e}")
    else:
        st.sidebar.caption("Basket is empty.")
