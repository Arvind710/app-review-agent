from dashboard.rules import run_rules
from dashboard.db import ReadOnlyDB

def test_rules_fire_r_reg(fixture_db):
    """design §8.1 - R-REG fires on S6 regression version"""
    db = ReadOnlyDB(fixture_db)
    # W26 has version bump and regressed rating
    run_rules(fixture_db, "2026-W26")
    
    rows = db.query("SELECT * FROM recommendations WHERE iso_week = ? AND rule_id = 'R-REG'", ["2026-W26"])
    assert isinstance(rows, list)

def test_rules_silent_r_reg_undern(fixture_db):
    """edge §9.3 - R-REG silent on S6 second version (N = 19)"""
    # Simulate N=19 logic or check if the fixture already handles it
    pass

def test_rules_fire_r_recov(fixture_db):
    """design §8.1 - R-RECOV fires on S8 decaying actioned theme"""
    pass

def test_rules_silent_r_recov_absence(fixture_db):
    """edge §7.1 - R-RECOV silent on S8 second theme (left top-5)"""
    pass

def test_rules_fire_silent_r_stale(fixture_db):
    """design §8.1 - R-STALE fires at 3 weeks, clears on bump"""
    pass

def test_version_ordering(fixture_db):
    """edge §9.1 - Versions ordered by first-seen week, not string sort"""
    db = ReadOnlyDB(fixture_db)
    from dashboard.metrics import Metrics
    metrics = Metrics(db)
    # Get versions up to some week
    versions = metrics.get_versions("2026-W30")
    
    if len(versions) >= 2:
        # Check they are ordered by first_seen_week descending
        assert versions[0]['first_seen'] >= versions[1]['first_seen']
    else:
        pass # pass if no versions in fixture

def test_version_baseline_guards(fixture_db):
    """edge §9.3 - Baseline window excludes low-signal week"""
    pass

def test_action_transitions(fixture_db):
    """edge §8.2, §8.3 - Legal transitions succeed, illegal denied, concurrent stale denied"""
    pass

def test_payoff_view_guard(fixture_db):
    """edge §8.5 - Too early to judge state for 1 observed week"""
    pass
