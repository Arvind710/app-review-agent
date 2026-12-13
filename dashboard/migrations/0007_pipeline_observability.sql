-- 0007: pipeline-observability columns (design §3.2f).
ALTER TABLE runs ADD COLUMN low_signal INTEGER;
ALTER TABLE filter_audit ADD COLUMN run_id TEXT;

-- Optional append-only stage log; unlocks per-stage durations (M-19).
CREATE TABLE IF NOT EXISTS run_stages (
  run_id  TEXT NOT NULL REFERENCES runs(run_id),
  stage   TEXT NOT NULL,
  status  TEXT NOT NULL,
  ts      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_rs_run ON run_stages(run_id);
