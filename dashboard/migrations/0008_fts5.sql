-- Phase D2: FTS5 virtual table for reviews
-- Uses the external content pattern targeting the 'reviews' table.
CREATE VIRTUAL TABLE IF NOT EXISTS reviews_fts USING fts5(
    review_id UNINDEXED,
    title,
    text,
    content='reviews',
    content_rowid='rowid'
);
