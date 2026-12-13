-- 0006: recommendations (design §3.2e). Week-keyed uniqueness; '-' sentinel for
-- non-theme rules because SQLite UNIQUE treats NULLs as distinct (edgecases §7.11).
CREATE TABLE IF NOT EXISTS recommendations (
  rec_id              TEXT PRIMARY KEY,
  iso_week            TEXT NOT NULL,
  run_id              TEXT NOT NULL REFERENCES runs(run_id),
  rule_id             TEXT NOT NULL,
  canonical_theme_id  TEXT NOT NULL DEFAULT '-',
  payload_json        TEXT NOT NULL,
  status              TEXT NOT NULL DEFAULT 'new'
                      CHECK (status IN ('new','seen','dismissed','actioned')),
  created_at          TEXT NOT NULL,
  UNIQUE (iso_week, rule_id, canonical_theme_id)
);
