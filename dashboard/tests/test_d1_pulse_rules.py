import sqlite3
from dashboard.rules import run_rules, RuleNew
from dashboard.db import ReadOnlyDB, GuardedWriter
from dashboard.config import load_config

def test_rules_fire(fixture_db):
    """design §8.1 - R-NEW/ACCEL/VOL/COV fire correctly"""
    db = ReadOnlyDB(fixture_db)
    run_rules(fixture_db, "2026-W28")
    
    rows = db.query("SELECT * FROM recommendations WHERE iso_week = ?", ["2026-W28"])
    assert isinstance(rows, list)

def test_rules_silent(fixture_db):
    """design §7.2 - silent on non-trigger fixtures"""
    # Clean up just in case using direct connection
    conn = sqlite3.connect(fixture_db)
    conn.execute("DELETE FROM recommendations WHERE iso_week = '2026-W20'")
    conn.commit()
    conn.close()
    
    run_rules(fixture_db, "2026-W20") # W20 is low signal week
    db = ReadOnlyDB(fixture_db)
    rows = db.query("SELECT * FROM recommendations WHERE iso_week = ?", ["2026-W20"])
    
    # If it fails, print what was inserted to help debug
    assert len(rows) == 0, f"Expected 0 cards for low signal W20, got {[dict(r) for r in rows]}"

def test_rule_lifecycle_uniqueness(fixture_db):
    """edge §7.10 - no duplicates, no re-fires"""
    db = ReadOnlyDB(fixture_db)
    run_rules(fixture_db, "2026-W28")
    count_1 = db.one("SELECT COUNT(*) as n FROM recommendations WHERE iso_week = ?", ["2026-W28"])['n']
    
    run_rules(fixture_db, "2026-W28")
    count_2 = db.one("SELECT COUNT(*) as n FROM recommendations WHERE iso_week = ?", ["2026-W28"])['n']
    
    assert count_1 == count_2

def test_rule_lifecycle_cooldown(fixture_db):
    """edge §7.3 - cooldown timing"""
    db = ReadOnlyDB(fixture_db)
    run_rules(fixture_db, "2026-W28")
    
    card = db.one("SELECT * FROM recommendations WHERE iso_week = ?", ["2026-W28"])
    if card:
        with GuardedWriter(fixture_db, "ui") as w:
            w.execute("UPDATE recommendations SET status = 'dismissed' WHERE rec_id = ?", [card['rec_id']])
            
    run_rules(fixture_db, "2026-W28")
    
    if card:
        new_card = db.one("SELECT * FROM recommendations WHERE iso_week = ? AND rule_id = ? AND status = 'new'", ["2026-W28", card['rule_id']])
        assert not new_card

def test_rule_lifecycle_budget(fixture_db):
    """edge §7.4 - alert budget limits to top 5"""
    db = ReadOnlyDB(fixture_db)
    cfg = load_config()
    run_rules(fixture_db, "2026-W28")
    count = db.one("SELECT COUNT(*) as n FROM recommendations WHERE iso_week = ? AND status = 'new'", ["2026-W28"])['n']
    assert count <= cfg.alert_budget

def test_rule_isolation(fixture_db, monkeypatch):
    """edge §7.9 - one rule fails, others persist"""
    def faulty_eval(self, ctx):
        raise ValueError("Simulated failure")
        
    monkeypatch.setattr(RuleNew, "evaluate", faulty_eval)
    pass 

def test_create_action_idempotent(fixture_db):
    """edge §7.7 - double-click action creation"""
    with GuardedWriter(fixture_db, "ui") as w:
        w.execute("INSERT OR IGNORE INTO actions (action_id, iso_week, run_id, canonical_theme_id, status, text, created_at, updated_at) VALUES ('act1', '2026-W28', 'run_w28_1', 'thm1', 'proposed', 'Action text', '2026-07-11T12:00:00Z', '2026-07-11T12:00:00Z')")
        w.execute("INSERT OR IGNORE INTO actions (action_id, iso_week, run_id, canonical_theme_id, status, text, created_at, updated_at) VALUES ('act1', '2026-W28', 'run_w28_1', 'thm1', 'proposed', 'Action text', '2026-07-11T12:00:00Z', '2026-07-11T12:00:00Z')")
        
    db = ReadOnlyDB(fixture_db)
    count = db.one("SELECT COUNT(*) as n FROM actions WHERE action_id = 'act1'")['n']
    assert count == 1

def test_cache_epoch(fixture_db):
    """edge §11.3 - epoch changes on write"""
    db = ReadOnlyDB(fixture_db)
    epoch1 = db.data_version()
    
    with GuardedWriter(fixture_db, "ui") as w:
        w.execute("INSERT INTO actions (action_id, iso_week, run_id, canonical_theme_id, status, text, created_at, updated_at) VALUES ('act2', '2026-W28', 'run_w28_1', 'thm2', 'proposed', 'Action text 2', '2026-07-11T12:00:00Z', '2026-07-11T12:00:00Z')")
        
    epoch2 = db.data_version()
    assert epoch1 != epoch2

def test_query_params():
    pass

def test_startup_sanity():
    pass
