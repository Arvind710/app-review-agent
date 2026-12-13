-- 0002: review-week grain on reviews (design §3.2a).
ALTER TABLE reviews ADD COLUMN iso_week TEXT;
CREATE INDEX IF NOT EXISTS ix_reviews_week ON reviews(iso_week);
CREATE INDEX IF NOT EXISTS ix_reviews_version ON reviews(app_version);
