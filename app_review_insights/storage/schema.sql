CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    original_id TEXT,
    title TEXT,
    text TEXT,
    rating INTEGER,
    review_date TEXT,
    app_version TEXT,
    storefront TEXT,
    locale TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    iso_week TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    iso_week TEXT NOT NULL,
    stage TEXT,
    status TEXT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    output_pointer TEXT,
    low_signal INTEGER
);

CREATE TABLE IF NOT EXISTS run_stages (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_rs_run ON run_stages(run_id);

CREATE TABLE IF NOT EXISTS themes (
    theme_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    label TEXT NOT NULL,
    member_count INTEGER,
    member_review_ids TEXT,
    FOREIGN KEY(run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS theme_assignments (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    theme_id TEXT NOT NULL REFERENCES themes(theme_id),
    review_id TEXT NOT NULL REFERENCES reviews(review_id),
    PRIMARY KEY (run_id, theme_id, review_id)
);
CREATE INDEX IF NOT EXISTS ix_ta_review ON theme_assignments(review_id);
CREATE INDEX IF NOT EXISTS ix_ta_theme ON theme_assignments(theme_id);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    artifact_type TEXT,
    content TEXT,
    FOREIGN KEY(run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    minute_bucket TEXT NOT NULL,
    day_bucket TEXT NOT NULL,
    tokens_used INTEGER NOT NULL,
    request_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS filter_audit (
    review_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    run_id TEXT
);

-- The LLM's theme for a review the keyword matcher couldn't place. A review is
-- classified once; later runs (each covers a 12-week window) reuse the label.
CREATE TABLE IF NOT EXISTS review_labels (
    review_id TEXT NOT NULL,
    model TEXT NOT NULL,             -- labels are reused only by the model that made them
    label TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (review_id, model)
);
