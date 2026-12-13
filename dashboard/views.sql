-- Idempotent Views for Dashboard Metric Layer

-- v_canonical_run: Resolves exactly one run per completed week.
-- Excludes failed/in_progress runs (status != 'completed').
-- Later completed run wins; deterministic tiebreak on equal timestamps (fallback to run_id).
DROP VIEW IF EXISTS v_canonical_run;
CREATE VIEW v_canonical_run AS
WITH completed_runs AS (
    SELECT 
        run_id,
        iso_week,
        timestamp,
        low_signal,
        ROW_NUMBER() OVER (
            PARTITION BY iso_week 
            ORDER BY timestamp DESC, run_id DESC
        ) as rn
    FROM runs
    WHERE status = 'completed'
)
SELECT run_id, iso_week, timestamp, low_signal
FROM completed_runs
WHERE rn = 1;

-- v_weekly_volume: Total admitted reviews per week.
-- Sourced from the reviews table for tracked storefront sources.
DROP VIEW IF EXISTS v_weekly_volume;
CREATE VIEW v_weekly_volume AS
SELECT 
    iso_week, 
    COUNT(review_id) as admitted_volume
FROM reviews
WHERE source IN ('app_store_in', 'play_store_in') -- as per design §5
GROUP BY iso_week;

-- v_weekly_health: Average rating per week for admitted reviews.
DROP VIEW IF EXISTS v_weekly_health;
CREATE VIEW v_weekly_health AS
SELECT 
    iso_week,
    COUNT(review_id) as rated_volume,
    AVG(rating) as average_rating
FROM reviews
WHERE rating IS NOT NULL
  AND source IN ('app_store_in', 'play_store_in')
GROUP BY iso_week;

-- v_theme_week: Canonical-run and same-week joins to prevent double counting.
-- A review is counted exactly once, in its own week, from canonical(w) only.
DROP VIEW IF EXISTS v_theme_week;
CREATE VIEW v_theme_week AS
SELECT 
    cr.iso_week,
    t.theme_id,
    t.label,
    ta.review_id
FROM v_canonical_run cr
JOIN themes t ON cr.run_id = t.run_id
JOIN theme_assignments ta ON t.theme_id = ta.theme_id
JOIN reviews r ON ta.review_id = r.review_id
WHERE r.iso_week = cr.iso_week;
