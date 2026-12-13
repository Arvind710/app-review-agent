import sqlite3
from pathlib import Path
from typing import List, Optional, Tuple
import json

from .models import (
    ReviewRecord,
    RunCheckpoint,
    ThemeRecord,
    FilterAuditRecord,
    ArtifactRecord,
)

class Storage:
    def __init__(self, db_path: str = "app_review_insights.db"):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        schema_path = Path(__file__).parent / "schema.sql"
        with open(schema_path, "r") as f:
            schema_sql = f.read()

        with sqlite3.connect(self.db_path, timeout=30.0) as conn:
            conn.executescript(schema_sql)

    def _get_connection(self):
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def get_review_labels(self, review_ids: List[str], model: str = "") -> dict:
        """Cached LLM theme labels for these reviews: {review_id: label}."""
        out = {}
        ids = list(review_ids)
        with self._get_connection() as conn:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                rows = conn.execute(
                    f"SELECT review_id, label FROM review_labels WHERE model = ? "
                    f"AND review_id IN ({','.join('?' * len(chunk))})",
                    [model, *chunk],
                ).fetchall()
                out.update({r["review_id"]: r["label"] for r in rows})
        return out

    def save_review_labels(self, labels: dict, model: str = ""):
        if not labels:
            return
        with self._get_connection() as conn:
            conn.executemany(
                "INSERT INTO review_labels (review_id, model, label) VALUES (?, ?, ?) "
                "ON CONFLICT(review_id, model) DO UPDATE SET label = excluded.label",
                [(rid, model, lab) for rid, lab in labels.items()],
            )

    def upsert_review(self, review: ReviewRecord):
        """Upsert a single review based on review_id."""
        self.upsert_reviews_batch([review])

    def upsert_reviews_batch(self, reviews: List[ReviewRecord]):
        """Upsert multiple reviews in a single transaction."""
        if not reviews:
            return
            
        sql = """
        INSERT INTO reviews (
            review_id, source, original_id, title, text, rating, 
            review_date, app_version, storefront, locale, iso_week
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(review_id) DO UPDATE SET
            source=excluded.source,
            original_id=excluded.original_id,
            title=excluded.title,
            text=excluded.text,
            rating=excluded.rating,
            review_date=excluded.review_date,
            app_version=excluded.app_version,
            storefront=excluded.storefront,
            locale=excluded.locale,
            iso_week=excluded.iso_week
        """
        
        data = [
            (
                r.review_id, r.source, r.original_id, r.title, r.text,
                r.rating, r.review_date, r.app_version, r.storefront, r.locale, r.iso_week
            ) for r in reviews
        ]
        
        with self._get_connection() as conn:
            conn.executemany(sql, data)

    def save_filter_audit(self, audit: FilterAuditRecord):
        """Save a filter audit record. Rejected reviews are not stored in the reviews table."""
        self.save_filter_audits_batch([audit])

    def save_filter_audits_batch(self, audits: List[FilterAuditRecord]):
        """Save multiple filter audit records in a single transaction."""
        if not audits:
            return
            
        sql = """
        INSERT INTO filter_audit (review_id, reason, run_id) 
        VALUES (?, ?, ?)
        ON CONFLICT(review_id) DO UPDATE SET reason=excluded.reason, run_id=excluded.run_id
        """
        
        data = [(a.review_id, a.reason, a.run_id) for a in audits]
        
        with self._get_connection() as conn:
            conn.executemany(sql, data)

    def get_window(self, since_date: str) -> List[ReviewRecord]:
        """Get reviews since a specific date."""
        sql = "SELECT * FROM reviews WHERE review_date >= ? ORDER BY review_date DESC"
        reviews = []
        with self._get_connection() as conn:
            cursor = conn.execute(sql, (since_date,))
            for row in cursor:
                reviews.append(ReviewRecord(
                    review_id=row['review_id'],
                    source=row['source'],
                    original_id=row['original_id'],
                    title=row['title'],
                    text=row['text'],
                    rating=row['rating'],
                    review_date=row['review_date'],
                    app_version=row['app_version'],
                    storefront=row['storefront'],
                    locale=row['locale'],
                    iso_week=row['iso_week'] if 'iso_week' in row.keys() else None
                ))
        return reviews

    def get_or_create_run(self, run_id: str, iso_week: str) -> RunCheckpoint:
        """Get an existing run or create a new one."""
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,))
            row = cursor.fetchone()
            if row:
                return RunCheckpoint(
                    run_id=row['run_id'],
                    iso_week=row['iso_week'],
                    stage=row['stage'],
                    status=row['status'],
                    output_pointer=row['output_pointer'],
                    timestamp=row['timestamp']
                )
            
            sql = """
            INSERT INTO runs (run_id, iso_week, stage, status) 
            VALUES (?, ?, ?, ?)
            """
            conn.execute(sql, (run_id, iso_week, 'init', 'pending'))
            return RunCheckpoint(run_id=run_id, iso_week=iso_week, stage='init', status='pending')

    def set_run_low_signal(self, run_id: str, low_signal: int):
        sql = "UPDATE runs SET low_signal = ? WHERE run_id = ?"
        with self._get_connection() as conn:
            conn.execute(sql, (low_signal, run_id))

    def record_checkpoint(self, checkpoint: RunCheckpoint):
        """Update the checkpoint for a run."""
        sql = """
        UPDATE runs 
        SET stage = ?, status = ?, output_pointer = ?, timestamp = CURRENT_TIMESTAMP
        WHERE run_id = ?
        """
        with self._get_connection() as conn:
            conn.execute(sql, (
                checkpoint.stage, 
                checkpoint.status, 
                checkpoint.output_pointer, 
                checkpoint.run_id
            ))

    def save_theme_set(self, themes: List[ThemeRecord]):
        """Save a list of themes and their assignments."""
        sql_themes = """
        INSERT INTO themes (theme_id, run_id, label, member_count, member_review_ids)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(theme_id) DO UPDATE SET
            label=excluded.label,
            member_count=excluded.member_count,
            member_review_ids=excluded.member_review_ids
        """
        sql_assignments = """
        INSERT OR IGNORE INTO theme_assignments (run_id, theme_id, review_id)
        VALUES (?, ?, ?)
        """
        with self._get_connection() as conn:
            for theme in themes:
                conn.execute(sql_themes, (
                    theme.theme_id, 
                    theme.run_id, 
                    theme.label, 
                    theme.member_count,
                    json.dumps(theme.member_review_ids)
                ))
                assignments_data = [(theme.run_id, theme.theme_id, rev_id) for rev_id in theme.member_review_ids]
                conn.executemany(sql_assignments, assignments_data)

    def log_usage(self, minute_bucket: str, day_bucket: str, tokens_used: int, request_count: int):
        """Log LLM usage."""
        sql = """
        INSERT INTO llm_usage (minute_bucket, day_bucket, tokens_used, request_count)
        VALUES (?, ?, ?, ?)
        """
        with self._get_connection() as conn:
            conn.execute(sql, (minute_bucket, day_bucket, tokens_used, request_count))

    def get_usage_since(self, bucket_type: str, bucket_val: str) -> Tuple[int, int]:
        """Get LLM usage for a specific bucket (e.g., minute_bucket or day_bucket)."""
        if bucket_type not in ('minute_bucket', 'day_bucket'):
            raise ValueError("bucket_type must be minute_bucket or day_bucket")
            
        sql = f"SELECT SUM(tokens_used), SUM(request_count) FROM llm_usage WHERE {bucket_type} = ?"
        with self._get_connection() as conn:
            cursor = conn.execute(sql, (bucket_val,))
            row = cursor.fetchone()
            if row and row[0] is not None:
                return row[0], row[1]
            return 0, 0

    def get_themes_for_run(self, run_id: str) -> List[ThemeRecord]:
        """Get themes for a specific run."""
        sql = "SELECT * FROM themes WHERE run_id = ?"
        themes = []
        with self._get_connection() as conn:
            cursor = conn.execute(sql, (run_id,))
            for row in cursor:
                themes.append(ThemeRecord(
                    theme_id=row['theme_id'],
                    run_id=row['run_id'],
                    label=row['label'],
                    member_count=row['member_count'],
                    member_review_ids=json.loads(row['member_review_ids'])
                ))
        return themes

    def get_reviews_by_ids(self, review_ids: List[str]) -> List[ReviewRecord]:
        """Get reviews by a list of IDs."""
        if not review_ids:
            return []
        placeholders = ','.join('?' for _ in review_ids)
        sql = f"SELECT * FROM reviews WHERE review_id IN ({placeholders})"
        reviews = []
        with self._get_connection() as conn:
            cursor = conn.execute(sql, tuple(review_ids))
            for row in cursor:
                reviews.append(ReviewRecord(
                    review_id=row['review_id'],
                    source=row['source'],
                    original_id=row['original_id'],
                    title=row['title'],
                    text=row['text'],
                    rating=row['rating'],
                    review_date=row['review_date'],
                    app_version=row['app_version'],
                    storefront=row['storefront'],
                    locale=row['locale'],
                    iso_week=row['iso_week'] if 'iso_week' in row.keys() else None
                ))
        return reviews

    def save_artifact(self, artifact: ArtifactRecord):
        """Save an artifact."""
        sql = """
        INSERT INTO artifacts (artifact_id, run_id, artifact_type, content)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(artifact_id) DO UPDATE SET
            run_id=excluded.run_id,
            content=excluded.content,
            artifact_type=excluded.artifact_type
        """
        with self._get_connection() as conn:
            conn.execute(sql, (
                artifact.artifact_id,
                artifact.run_id,
                artifact.artifact_type,
                artifact.content
            ))

    def get_artifact(self, artifact_id: str) -> Optional[ArtifactRecord]:
        """Get an artifact by ID."""
        sql = "SELECT * FROM artifacts WHERE artifact_id = ?"
        with self._get_connection() as conn:
            cursor = conn.execute(sql, (artifact_id,))
            row = cursor.fetchone()
            if row:
                return ArtifactRecord(
                    artifact_id=row['artifact_id'],
                    run_id=row['run_id'],
                    artifact_type=row['artifact_type'],
                    content=row['content']
                )
            return None

    def get_filter_audit_counts_since(self, since_ts: str) -> dict:
        """Get filter audit counts grouped by reason since a timestamp."""
        sql = "SELECT reason, COUNT(*) as cnt FROM filter_audit WHERE created_at >= ? GROUP BY reason"
        counts = {}
        with self._get_connection() as conn:
            cursor = conn.execute(sql, (since_ts,))
            for row in cursor:
                counts[row['reason']] = row['cnt']
        return counts

    def get_llm_usage_since_time(self, since_ts: str) -> Tuple[int, int]:
        """Get total LLM tokens and requests since a timestamp."""
        sql = "SELECT SUM(tokens_used), SUM(request_count) FROM llm_usage WHERE ts >= ?"
        with self._get_connection() as conn:
            cursor = conn.execute(sql, (since_ts,))
            row = cursor.fetchone()
            if row and row[0] is not None:
                return row[0], row[1]
            return 0, 0
