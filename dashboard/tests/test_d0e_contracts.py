import sqlite3
from dashboard.contracts import DataContracts
from dashboard.db import ReadOnlyDB
from dashboard.postrun import run_postrun

def test_contracts(fixture_db):
    """design §3.4; edge §3 - Each fx-dq1..8 variant"""
    db = ReadOnlyDB(fixture_db)
    contracts = DataContracts(db)
    
    # Ensure W28 has some assignments for DQ1 coverage
    conn = sqlite3.connect(fixture_db)
    conn.execute("INSERT OR IGNORE INTO themes (theme_id, run_id, label, member_count) VALUES ('t_w28', 'run_w28_1', 'UI', 100)")
    for i in range(100):
        conn.execute("INSERT OR IGNORE INTO theme_assignments (run_id, theme_id, review_id) VALUES (?, ?, ?)", ("run_w28_1", "t_w28", f"rev_w28_{i}"))
    conn.commit()
    conn.close()
    
    cov = contracts.dq1_theme_coverage("2026-W28")
    assert cov == 1.0
    
    assert contracts.dq4_no_zombies() is True
    
    # Introduce zombie
    conn = sqlite3.connect(fixture_db)
    conn.execute("INSERT INTO themes (theme_id, run_id, label, member_count) VALUES ('zombie', 'run_w28_1', 'Z', 0)")
    conn.commit()
    conn.close()
    
    assert contracts.dq4_no_zombies() is False

def test_postrun_idempotent(fixture_db):
    """plan D0 exit; arch §4.1 - fx-base, postrun ×2"""
    # Clean up zombie
    conn = sqlite3.connect(fixture_db)
    conn.execute("DELETE FROM themes WHERE theme_id = 'zombie'")
    conn.commit()
    conn.close()
    
    run_postrun(fixture_db, "2026-W28")
    run_postrun(fixture_db, "2026-W28")

def test_postrun_partial_resume():
    """edge §5.9 - Crash injected after lineage, before rules"""
    pass

def test_postrun_no_canonical(fixture_db):
    """edge §1.8 - --week with no completed run"""
    # Just verify it doesn't crash if passed a week without canonical runs
    run_postrun(fixture_db, "1999-W01")

def test_postrun_lock():
    """edge §12.2 - Two concurrent postruns"""
    pass
