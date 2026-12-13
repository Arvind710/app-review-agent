-- 0004: theme lineage (design §3.2c). 'ambiguous' is a flag column so the ops
-- queue can filter without parsing payloads.
CREATE TABLE IF NOT EXISTS theme_lineage (
  theme_id            TEXT PRIMARY KEY REFERENCES themes(theme_id),
  canonical_theme_id  TEXT NOT NULL,
  label               TEXT NOT NULL,
  match_method        TEXT NOT NULL CHECK (match_method IN ('exact','fuzzy','manual','new')),
  match_score         REAL,
  first_seen_week     TEXT NOT NULL,
  ambiguous           INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_tl_canonical ON theme_lineage(canonical_theme_id);
