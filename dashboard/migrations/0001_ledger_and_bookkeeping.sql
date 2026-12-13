-- 0001: migration ledger (also created defensively by the runner) plus the
-- dashboard's own bookkeeping tables (postrun log, DQ results, advisory lock).
CREATE TABLE IF NOT EXISTS schema_migrations (
  version    TEXT PRIMARY KEY,
  applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dq_results (
  contract_id TEXT NOT NULL,
  run_at      TEXT NOT NULL,
  passed      INTEGER NOT NULL,
  detail      TEXT,
  PRIMARY KEY (contract_id, run_at)
);

CREATE TABLE IF NOT EXISTS postrun_log (
  run_at   TEXT NOT NULL,
  step     TEXT NOT NULL,
  status   TEXT NOT NULL,
  detail   TEXT
);

CREATE TABLE IF NOT EXISTS postrun_lock (
  lock_id     INTEGER PRIMARY KEY CHECK (lock_id = 1),
  acquired_at TEXT NOT NULL,
  holder      TEXT NOT NULL
);
