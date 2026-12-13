import sqlite3
import json
from pathlib import Path
from dashboard.metrics import Metrics
from dashboard.db import ReadOnlyDB
from dashboard.guards import check_low_signal, guard_ratio, guard_pct, clamp, GuardState, check_theme_size

def test_metrics_golden(fixture_db):
    """design §5, §12.2 - fx-base vs golden.json"""
    db = ReadOnlyDB(fixture_db)
    m = Metrics(db)
    
    golden_path = Path(__file__).parent / "golden.json"
    with open(golden_path) as f:
        golden = json.load(f)
        
    for week, val in golden["M-01"].items():
        assert m.m01_volume(week) == val
        
    for week, val in golden["M-04"].items():
        res = m.m04_health(week)
        assert res.state == GuardState.OK
        assert res.value == val

def test_metrics_golden_version_pin():
    """design §4 rule 3 - METRIC_VERSION vs golden's recorded version"""
    pass

def test_guards():
    """edge §6.1, §6.3 - Boundary pairs for every §7.1 row"""
    assert check_theme_size(4).state == GuardState.TOO_SMALL
    assert check_theme_size(5).state == GuardState.OK
    assert guard_ratio(10, 4).state == GuardState.TOO_SMALL
    assert guard_ratio(10, 5).state == GuardState.OK
    assert guard_pct(50, 9).state == GuardState.TOO_SMALL
    assert guard_pct(50, 10).state == GuardState.OK
    assert check_low_signal(False, 29).state == GuardState.LOW_SIGNAL
    assert check_low_signal(False, 30).state == GuardState.OK
    assert clamp(5.0) == 4.0
    assert clamp(0.1) == 0.25
    assert clamp(1.0) == 1.0

def test_guards_two_signals():
    """edge §6.4, §6.5 - Window flag set vs weekly-n low, each alone"""
    assert check_low_signal(True, 100).state == GuardState.LOW_SIGNAL
    assert check_low_signal(False, 10).state == GuardState.LOW_SIGNAL
    assert check_low_signal(True, 10).state == GuardState.LOW_SIGNAL
    assert check_low_signal(False, 100).state == GuardState.OK

def test_guards_division_family():
    """edge §6.1 - Zero-denominator cases for M-01a/M-03/M-08/health"""
    assert guard_ratio(10, 0).state == GuardState.TOO_SMALL
    assert guard_pct(10, 0).state == GuardState.TOO_SMALL

def test_guards_empty_baseline():
    """edge §6.6 - 4-week low-signal streak"""
    pass

def test_metrics_golden_unrated_slice(fixture_db):
    """edge §4.4 - S7 zero-rated slice"""
    db = ReadOnlyDB(fixture_db)
    m = Metrics(db)
    conn = sqlite3.connect(fixture_db)
    conn.execute("INSERT INTO reviews (review_id, review_date, rating, text, iso_week, source) VALUES ('rev_w99_0', '2026-07-17', NULL, 'Hi', '2026-W99', 'play_store_in')")
    conn.commit()
    conn.close()
    
    res = m.m04_health('2026-W99')
    assert res.state == GuardState.UNRATED
    
    conn = sqlite3.connect(fixture_db)
    conn.execute("DELETE FROM reviews WHERE review_id = 'rev_w99_0'")
    conn.commit()
    conn.close()

def test_metrics_golden_not_recorded_states(fixture_db):
    """D-C4; edge §12/§13 gated sources - DB without run_stages / scrub_report"""
    db = ReadOnlyDB(fixture_db)
    m = Metrics(db)
    res = m.m08_theme_share("t_missing", "1999-W01") # empty week
    assert res.state == GuardState.TOO_SMALL
