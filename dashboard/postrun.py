"""Postrun orchestration (design §2.1).

Runs schema migrations, applies views, and executes data quality contracts
after the core pipeline completes its work. 
"""
import logging
from dashboard.db import apply_migrations, apply_views, ReadOnlyDB
from dashboard.contracts import DataContracts
import sqlite3

logger = logging.getLogger(__name__)

def refresh_fts(db_path: str):
    """Incrementally refresh the FTS5 index for reviews."""
    logger.info("Refreshing FTS5 index...")
    conn = sqlite3.connect(db_path)
    try:
        # We need to insert missing rows into reviews_fts.
        # SQLite FTS5 external content tables can be rebuilt with:
        # INSERT INTO reviews_fts(reviews_fts) VALUES('rebuild');
        # Since it's fast enough on small DBs, we'll do a full rebuild for simplicity and robustness.
        # A more complex incremental logic would track a high-water mark.
        conn.execute("INSERT INTO reviews_fts(reviews_fts) VALUES('rebuild')")
        conn.commit()
        logger.info("FTS5 index refreshed.")
    except sqlite3.OperationalError as e:
        logger.warning(f"Could not refresh FTS5 index (maybe not created yet?): {e}")
    finally:
        conn.close()

def run_postrun(db_path: str, iso_week: str):
    logger.info("Starting dashboard postrun orchestration.")
    
    # 1. Migrations
    logger.info("Applying schema migrations...")
    # apply_migrations creates its own connections and handles DDL
    applied = apply_migrations(db_path)
    if applied:
        logger.info(f"Applied {len(applied)} migrations: {applied}")
    else:
        logger.info("Schema up to date.")
        
    # 2. Views
    logger.info("Applying idempotent views...")
    apply_views(db_path)
    
    # 2.5 FTS Index
    refresh_fts(db_path)
    
    # 3. Data Contracts
    logger.info("Verifying data contracts...")
    ro_db = ReadOnlyDB(db_path)
    contracts = DataContracts(ro_db)
    
    try:
        contracts.assert_all(iso_week)
        logger.info("Data contracts passed.")
    except Exception as e:
        logger.error(f"Data contract violation: {e}")
        # In a real environment, this might alert or halt downstreams
        raise
        
    # 4. Rules Engine
    logger.info("Running rules engine...")
    try:
        from dashboard.rules import run_rules
        run_rules(db_path, iso_week)
        logger.info("Rules engine completed successfully.")
    except Exception as e:
        logger.error(f"Rules engine failed: {e}")
        raise
        
    logger.info("Dashboard postrun orchestration completed successfully.")

if __name__ == "__main__":
    import sys
    db = sys.argv[1] if len(sys.argv) > 1 else "app_review_insights.db"
    week = sys.argv[2] if len(sys.argv) > 2 else "2026-W28"
    
    logging.basicConfig(level=logging.INFO)
    run_postrun(db, week)
