"""Re-run theme assignment over stored reviews, one run per ISO week.

Creates a new completed run per week (newest completed run per week becomes
the canonical run for the dashboard), assigns themes with the per-review
assigner, and backfills theme_lineage by exact label match across weeks.

Usage: python -m app_review_insights.orchestrate.relabel [db_path]
"""
import logging
import sqlite3
import sys
import uuid
from datetime import datetime, timezone

from app_review_insights.config import load_config
from app_review_insights.storage.db import Storage
from app_review_insights.storage.models import ReviewRecord
from app_review_insights.cluster.taxonomy import TaxonomyManager
from app_review_insights.cluster.assign import ClusterAssigner

logger = logging.getLogger(__name__)


def _load_reviews(conn: sqlite3.Connection, iso_week: str) -> list[ReviewRecord]:
    rows = conn.execute("SELECT * FROM reviews WHERE iso_week = ?", (iso_week,)).fetchall()
    return [
        ReviewRecord(
            review_id=r["review_id"], source=r["source"], original_id=r["original_id"] or "",
            title=r["title"] or "", text=r["text"] or "", rating=r["rating"],
            review_date=r["review_date"] or "", app_version=r["app_version"] or "",
            storefront=r["storefront"] or "", locale=r["locale"] or "",
        )
        for r in rows
    ]


def relabel(db_path: str = "app_review_insights.db", groq_client=None) -> dict:
    config = load_config()
    storage = Storage(db_path)
    assigner = ClusterAssigner(config, TaxonomyManager(config), groq_client)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    weeks = [r["iso_week"] for r in conn.execute(
        "SELECT DISTINCT iso_week FROM reviews ORDER BY iso_week"
    )]
    logger.info("Relabeling weeks: %s", weeks)

    summary = {}
    prior_labels: list[str] = []
    run_ids: dict[str, str] = {}
    for week in weeks:
        reviews = _load_reviews(conn, week)
        if not reviews:
            continue
        run_id = f"run_relabel_{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        low_signal = int(len(reviews) < config.low_signal_threshold)
        conn.execute(
            "INSERT INTO runs (run_id, iso_week, stage, status, timestamp, low_signal) "
            "VALUES (?, ?, 'relabel', 'completed', ?, ?)",
            (run_id, week, now, low_signal),
        )
        conn.commit()

        themes = assigner.assign_themes(reviews, run_id, prior_labels=prior_labels)
        storage.save_theme_set(themes)
        run_ids[week] = run_id
        prior_labels = [t.label for t in themes]
        summary[week] = {t.label: t.member_count for t in themes}
        logger.info("%s: %d reviews -> %s", week, len(reviews), summary[week])

    # Lineage backfill: labels are stable strings, so exact match across weeks.
    first_seen: dict[str, tuple[str, str]] = {}  # label -> (week, theme_id)
    lineage_rows = []
    for week in weeks:
        run_id = run_ids.get(week)
        if not run_id:
            continue
        themes = conn.execute(
            "SELECT theme_id, label FROM themes WHERE run_id = ?", (run_id,)
        ).fetchall()
        for t in themes:
            label = t["label"]
            if label not in first_seen:
                first_seen[label] = (week, t["theme_id"])
                method = "new"
            else:
                method = "exact"
            lineage_rows.append(
                (t["theme_id"], first_seen[label][1], label, method, 1.0, first_seen[label][0])
            )
    conn.executemany(
        "INSERT OR REPLACE INTO theme_lineage "
        "(theme_id, canonical_theme_id, label, match_method, match_score, first_seen_week, ambiguous) "
        "VALUES (?, ?, ?, ?, ?, ?, 0)",
        lineage_rows,
    )
    conn.commit()
    conn.close()
    logger.info("Lineage backfilled for %d themes across %d labels", len(lineage_rows), len(first_seen))
    return summary


def _build_groq_client(db_path: str):
    """Best-effort Groq client for residual classification; None if unavailable."""
    try:
        from app_review_insights.llm.groq_client import GroqClient
        from app_review_insights.llm.budget import TokenBudgetGuard

        config = load_config()
        return GroqClient(config.groq_api_key, TokenBudgetGuard(Storage(db_path)), model=config.groq_model_name)
    except Exception as e:
        logger.warning("Groq client unavailable, residuals stay unthemed: %s", e)
        return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    db = sys.argv[1] if len(sys.argv) > 1 else "app_review_insights.db"
    relabel(db, groq_client=_build_groq_client(db))
