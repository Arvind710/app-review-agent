import sqlite3

def test_canonical_run_resolution(fixture_db):
    """edge §1.1–1.3; DQ-8 - S1 (failed+retry week; double-completed week)"""
    conn = sqlite3.connect(fixture_db)
    conn.row_factory = sqlite3.Row
    
    rows = conn.execute("SELECT iso_week, run_id FROM v_canonical_run ORDER BY iso_week").fetchall()
    canonical_runs = {r["iso_week"]: r["run_id"] for r in rows}
    
    # Assert W21 resolves to late run
    assert canonical_runs.get("2026-W21") == "run_w21_late"
    
    # Assert W24 resolves to retry (since the other is failed)
    assert canonical_runs.get("2026-W24") == "run_w24_retry"
    
    # Check that failed runs are not in canonical
    assert "run_w24_failed" not in canonical_runs.values()
    
    conn.close()

def test_canonical_run_no_double_count(fixture_db):
    """edge §4.1; D-C8 - S2 (review assigned by 3 runs)"""
    conn = sqlite3.connect(fixture_db)
    conn.row_factory = sqlite3.Row
    conn.execute("INSERT INTO themes (run_id, theme_id, label) VALUES ('run_w21_early', 't_w21_1', 'Bug')")
    conn.execute("INSERT INTO themes (run_id, theme_id, label) VALUES ('run_w21_late', 't_w21_2', 'Bug')")
    
    for i in range(5):
        # assign same reviews to both runs
        conn.execute("INSERT INTO theme_assignments (run_id, theme_id, review_id) VALUES (?, ?, ?)", ("run_w21_early", "t_w21_1", f"rev_w21_{i}"))
        conn.execute("INSERT INTO theme_assignments (run_id, theme_id, review_id) VALUES (?, ?, ?)", ("run_w21_late", "t_w21_2", f"rev_w21_{i}"))
    
    conn.commit()
    
    # Query v_theme_week for W21. It should only return assignments for the canonical run (run_w21_late)
    rows = conn.execute("SELECT review_id, theme_id FROM v_theme_week WHERE iso_week = '2026-W21'").fetchall()
    
    assert len(rows) == 5
    for r in rows:
        assert r["theme_id"] == "t_w21_2" # Only from late run
        
    conn.close()

def test_canonical_run_no_run_week(fixture_db):
    """edge §1.7, §4.3 - Week with reviews, zero runs"""
    conn = sqlite3.connect(fixture_db)
    
    # Insert reviews for W30 without any runs
    for i in range(10):
        conn.execute(
            "INSERT INTO reviews (review_id, review_date, rating, text, iso_week, source) VALUES (?, ?, ?, ?, ?, ?)",
            (f"rev_w30_{i}", "2026-07-24", 5, "Nice", "2026-W30", "play_store_in")
        )
    conn.commit()
    
    # Volume should exist
    vol = conn.execute("SELECT admitted_volume FROM v_weekly_volume WHERE iso_week = '2026-W30'").fetchone()
    assert vol is not None
    assert vol[0] == 10
    
    # No canonical run should exist
    run = conn.execute("SELECT run_id FROM v_canonical_run WHERE iso_week = '2026-W30'").fetchone()
    assert run is None
    
    # No themes should exist
    themes = conn.execute("SELECT COUNT(*) FROM v_theme_week WHERE iso_week = '2026-W30'").fetchone()[0]
    assert themes == 0
    
    conn.close()

def test_week_arithmetic():
    """edge §2.1–2.2 - S11 (year boundary + W53)"""
    from dashboard.weeks import prior_weeks
    # 2020 has 53 ISO weeks
    res = prior_weeks("2021-W02", 4)
    assert res == ["2021-W01", "2020-W53", "2020-W52", "2020-W51"]

def test_iso_recompute_on_upsert(fixture_db):
    """edge §2.6 - S10 (moved review_date)"""
    conn = sqlite3.connect(fixture_db)
    # Insert a fresh review to avoid corrupting W28/W29 totals
    conn.execute("INSERT INTO reviews (review_id, review_date, rating, text, iso_week, source) VALUES ('rev_move_test', '2026-07-10', 3, 'Meh', '2026-W28', 'play_store_in')")
    conn.execute("UPDATE reviews SET review_date = '2026-07-17', iso_week = '2026-W29' WHERE review_id = 'rev_move_test'")
    conn.commit()
    
    iso = conn.execute("SELECT iso_week FROM reviews WHERE review_id = 'rev_move_test'").fetchone()[0]
    assert iso == '2026-W29'
    
    conn.execute("DELETE FROM reviews WHERE review_id = 'rev_move_test'")
    conn.commit()
    conn.close()
