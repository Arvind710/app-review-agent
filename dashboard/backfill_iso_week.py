"""Backfill iso_week on historical reviews. Idempotent: fills NULLs only."""
import sqlite3
import datetime

def backfill(db_path: str = "app_review_insights.db"):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT review_id, review_date FROM reviews WHERE iso_week IS NULL AND review_date IS NOT NULL").fetchall()
        
        updates = []
        for r in rows:
            try:
                # review_date format is typically YYYY-MM-DD
                d = datetime.datetime.strptime(r['review_date'][:10], "%Y-%m-%d").date()
                y, w, _ = d.isocalendar()
                iso_week = f"{y}-W{w:02d}"
                updates.append((iso_week, r['review_id']))
            except ValueError:
                pass
                
        if updates:
            conn.executemany("UPDATE reviews SET iso_week = ? WHERE review_id = ?", updates)
            conn.commit()
            print(f"Backfilled iso_week for {len(updates)} reviews.")
        else:
            print("No reviews needed iso_week backfill.")
    finally:
        conn.close()

if __name__ == "__main__":
    import sys
    db = sys.argv[1] if len(sys.argv) > 1 else "app_review_insights.db"
    backfill(db)
