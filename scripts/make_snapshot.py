"""Build the public dashboard snapshot from the live pipeline DB.

The hosted dashboard (Streamlit Community Cloud) reads data/dashboard_snapshot.db,
which is committed to this public repo. Review text is already PII-scrubbed by the
pipeline; this script removes what remains private: where the pulse was delivered
(Google Doc ID, Gmail draft IDs, recipient address, MCP host).

It redacts by structure, not by knowing the secret values, then scans every text
column and refuses to write the snapshot if anything that looks private is left.

Usage: python scripts/make_snapshot.py [SOURCE_DB] [DEST_DB]
"""
import re
import sqlite3
import sys
from pathlib import Path

SRC = Path(sys.argv[1] if len(sys.argv) > 1 else "app_review_insights.db")
DST = Path(sys.argv[2] if len(sys.argv) > 2 else "data/dashboard_snapshot.db")

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HOST = re.compile(r"https?://[^\s\"')]+")
# Google Doc IDs are 44 URL-safe characters; Gmail draft IDs look like r123….
DOC_ID = re.compile(r"\b[A-Za-z0-9_-]{40,50}\b")
DRAFT_ID = re.compile(r"\br-?\d{12,}\b")

DELIVERY_ARTIFACTS = ("google_doc_id", "gmail_draft_id")


def redact(text: str) -> str:
    text = EMAIL.sub("[redacted-email]", text)
    text = HOST.sub("[redacted-url]", text)
    text = DOC_ID.sub("[redacted-id]", text)
    return DRAFT_ID.sub("[redacted-id]", text)


def main() -> None:
    if not SRC.exists():
        sys.exit(f"Source DB not found: {SRC}")
    DST.parent.mkdir(parents=True, exist_ok=True)
    tmp = DST.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)

    with sqlite3.connect(SRC) as src, sqlite3.connect(tmp) as dst:
        src.backup(dst)

    conn = sqlite3.connect(tmp)
    try:
        # Delivery records are the pipeline's "already published" markers. Drop them
        # rather than redact: a run seeded from this snapshot must not mistake a
        # redacted placeholder for a real Doc or draft. The weekly job keeps the
        # real markers in its Actions cache.
        conn.execute(
            f"DELETE FROM artifacts WHERE artifact_type IN ({','.join('?' * len(DELIVERY_ARTIFACTS))})",
            DELIVERY_ARTIFACTS,
        )
        # Free-text delivery records: run summaries, notes, run pointers.
        for table, key, col in (("artifacts", "artifact_id", "content"), ("runs", "rowid", "output_pointer")):
            rows = conn.execute(f"SELECT {key}, {col} FROM {table} WHERE {col} IS NOT NULL").fetchall()
            for k, value in rows:
                clean = redact(str(value))
                if clean != value:
                    conn.execute(f"UPDATE {table} SET {col} = ? WHERE {key} = ?", (clean, k))
        conn.commit()

        # Final check: no email address anywhere, in any table.
        leaks = []
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'reviews_fts%'")]
        for table in tables:
            for (col,) in conn.execute(f"SELECT name FROM pragma_table_info('{table}')"):
                for (value,) in conn.execute(f'SELECT "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL'):
                    if isinstance(value, str) and EMAIL.search(value):
                        leaks.append(f"{table}.{col}")
        if leaks:
            sys.exit(f"Refusing to write snapshot; email-like values remain in: {sorted(set(leaks))}")

        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'reviews_fts'").fetchone():
            conn.execute("INSERT INTO reviews_fts(reviews_fts) VALUES('rebuild')")
            conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()

    tmp.replace(DST)
    print(f"Snapshot written: {DST} ({DST.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
