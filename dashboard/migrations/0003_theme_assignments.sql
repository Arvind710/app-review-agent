-- 0003: theme membership as rows (design §3.2b).
CREATE TABLE IF NOT EXISTS theme_assignments (
  run_id     TEXT NOT NULL REFERENCES runs(run_id),
  theme_id   TEXT NOT NULL REFERENCES themes(theme_id),
  review_id  TEXT NOT NULL REFERENCES reviews(review_id),
  PRIMARY KEY (run_id, theme_id, review_id)
);
CREATE INDEX IF NOT EXISTS ix_ta_review ON theme_assignments(review_id);
CREATE INDEX IF NOT EXISTS ix_ta_theme  ON theme_assignments(theme_id);
