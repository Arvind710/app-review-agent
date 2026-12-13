import sqlite3
import os
from pathlib import Path

def create_fixture_db(db_path: str):
    if os.path.exists(db_path):
        os.remove(db_path)
        
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    
    # Init schema
    schema_path = Path(__file__).parents[3] / "app_review_insights" / "storage" / "schema.sql"
    with open(schema_path, "r") as f:
        conn.executescript(f.read())
        
    # Apply dashboard migrations and views
    from dashboard.db import apply_migrations, apply_views
    apply_migrations(db_path)
    apply_views(db_path)
        
    # --- Generate Data ---
    
    # 1. Base week W20: Low signal (n=14) [S7]
    for i in range(14):
        conn.execute(
            "INSERT INTO reviews (review_id, review_date, rating, text, iso_week, source) VALUES (?, ?, ?, ?, ?, ?)",
            (f"rev_w20_{i}", "2026-05-15", 5, "Great", "2026-W20", "play_store_in")
        )
    conn.execute(
        "INSERT INTO runs (run_id, iso_week, status, low_signal) VALUES (?, ?, ?, ?)",
        ("run_w20_1", "2026-W20", "completed", 1)
    )
        
    # 2. Week W21: Two completed runs (S1)
    for i in range(50):
        conn.execute(
            "INSERT INTO reviews (review_id, review_date, rating, text, iso_week, source) VALUES (?, ?, ?, ?, ?, ?)",
            (f"rev_w21_{i}", "2026-05-22", 1, "Bad", "2026-W21", "app_store_in")
        )
    # Earlier run
    conn.execute(
        "INSERT INTO runs (run_id, iso_week, status, timestamp, low_signal) VALUES (?, ?, ?, ?, ?)",
        ("run_w21_early", "2026-W21", "completed", "2026-05-23 10:00:00", 0)
    )
    # Later run (should be canonical)
    conn.execute(
        "INSERT INTO runs (run_id, iso_week, status, timestamp, low_signal) VALUES (?, ?, ?, ?, ?)",
        ("run_w21_late", "2026-W21", "completed", "2026-05-23 14:00:00", 0)
    )
    
    # 3. Week W24: Failed run + completed retry (S1)
    for i in range(40):
        conn.execute(
            "INSERT INTO reviews (review_id, review_date, rating, text, iso_week, source) VALUES (?, ?, ?, ?, ?, ?)",
            (f"rev_w24_{i}", "2026-06-12", 4, "Good", "2026-W24", "play_store_in")
        )
    # Failed run
    conn.execute(
        "INSERT INTO runs (run_id, iso_week, status, timestamp, low_signal) VALUES (?, ?, ?, ?, ?)",
        ("run_w24_failed", "2026-W24", "failed", "2026-06-13 10:00:00", 0)
    )
    # Completed retry
    conn.execute(
        "INSERT INTO runs (run_id, iso_week, status, timestamp, low_signal) VALUES (?, ?, ?, ?, ?)",
        ("run_w24_retry", "2026-W24", "completed", "2026-06-13 12:00:00", 0)
    )
    
    # 4. Week W28: Normal week (100 reviews)
    for i in range(100):
        conn.execute(
            "INSERT INTO reviews (review_id, review_date, rating, text, iso_week, source) VALUES (?, ?, ?, ?, ?, ?)",
            (f"rev_w28_{i}", "2026-07-10", 3, "Meh", "2026-W28", "play_store_in")
        )
    conn.execute(
        "INSERT INTO runs (run_id, iso_week, status, timestamp, low_signal) VALUES (?, ?, ?, ?, ?)",
        ("run_w28_1", "2026-W28", "completed", "2026-07-11 10:00:00", 0)
    )
    
    conn.commit()
    conn.close()

if __name__ == "__main__":
    create_fixture_db("test_fixture.db")
