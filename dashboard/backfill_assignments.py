"""Backfill theme_assignments from historical member_review_ids JSON."""
import sqlite3
import json

def backfill(db_path: str = "app_review_insights.db"):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT run_id, theme_id, member_review_ids FROM themes").fetchall()
        
        assignments = []
        for r in rows:
            if not r['member_review_ids']:
                continue
            try:
                rev_ids = json.loads(r['member_review_ids'])
                for rev_id in rev_ids:
                    assignments.append((r['run_id'], r['theme_id'], rev_id))
            except json.JSONDecodeError:
                print(f"Warning: malformed member_review_ids on theme {r['theme_id']}")
                
        if assignments:
            conn.executemany(
                "INSERT OR IGNORE INTO theme_assignments (run_id, theme_id, review_id) VALUES (?, ?, ?)",
                assignments
            )
            conn.commit()
            print(f"Backfilled {len(assignments)} theme assignments.")
        else:
            print("No theme assignments to backfill.")
    finally:
        conn.close()

if __name__ == "__main__":
    import sys
    db = sys.argv[1] if len(sys.argv) > 1 else "app_review_insights.db"
    backfill(db)
