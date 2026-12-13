-- 0005: actions (design §3.2d). Dashboard-side inserts only.
CREATE TABLE IF NOT EXISTS actions (
  action_id           TEXT PRIMARY KEY,
  iso_week            TEXT NOT NULL,
  run_id              TEXT NOT NULL REFERENCES runs(run_id),
  canonical_theme_id  TEXT NOT NULL,
  text                TEXT NOT NULL,
  status              TEXT NOT NULL DEFAULT 'proposed'
                      CHECK (status IN ('proposed','accepted','in_progress','done','dropped')),
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);
