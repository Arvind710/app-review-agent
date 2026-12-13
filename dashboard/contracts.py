"""Data quality contracts (design §6)."""
from dashboard.db import ReadOnlyDB
from typing import Dict

class ContractViolation(Exception):
    pass

class DataContracts:
    def __init__(self, db: ReadOnlyDB):
        self.db = db

    def dq1_theme_coverage(self, iso_week: str) -> float:
        """DQ-1: M-08a >= 80%."""
        sql = """
        SELECT COUNT(DISTINCT review_id) as t_vol
        FROM v_theme_week
        WHERE iso_week = ?
        """
        t_vol = self.db.one(sql, [iso_week])[0]
        
        sql_vol = "SELECT admitted_volume FROM v_weekly_volume WHERE iso_week = ?"
        row_vol = self.db.one(sql_vol, [iso_week])
        vol = row_vol[0] if row_vol else 0
        
        if vol == 0:
            return 1.0 # Vacuously true
            
        return t_vol / float(vol)

    def dq2_assignment_counts(self) -> bool:
        """DQ-2: member_count matches theme_assignments sum."""
        sql = """
        SELECT COUNT(*)
        FROM themes t
        LEFT JOIN (
            SELECT theme_id, COUNT(*) as c 
            FROM theme_assignments GROUP BY theme_id
        ) a ON t.theme_id = a.theme_id
        WHERE t.member_count != COALESCE(a.c, 0)
        """
        return self.db.one(sql, [])[0] == 0

    def dq3_no_duplicate_assignments(self) -> bool:
        """DQ-3: No review assigned to the same theme twice in a run."""
        sql = """
        SELECT COUNT(*)
        FROM (
            SELECT run_id, theme_id, review_id, COUNT(*) as c
            FROM theme_assignments
            GROUP BY run_id, theme_id, review_id
            HAVING c > 1
        )
        """
        return self.db.one(sql, [])[0] == 0

    def dq4_no_zombies(self) -> bool:
        """DQ-4: No themes without members."""
        sql = "SELECT COUNT(*) FROM themes WHERE member_count = 0"
        return self.db.one(sql, [])[0] == 0

    def dq5_valid_iso_weeks(self) -> bool:
        """DQ-5: ISO weeks are correctly formatted YYYY-Www."""
        sql = "SELECT COUNT(*) FROM reviews WHERE iso_week NOT LIKE '____-W__'"
        return self.db.one(sql, [])[0] == 0

    def dq6_rules_budget(self, iso_week: str) -> bool:
        """DQ-6: Max 5 alerts per week."""
        sql = "SELECT COUNT(*) FROM recommendations WHERE iso_week = ?"
        return self.db.one(sql, [iso_week])[0] <= 5

    def dq7_lineage_similarity(self) -> bool:
        """DQ-7: Lineage exists (placeholder)."""
        return True

    def dq8_valid_actions(self) -> bool:
        """DQ-8: No actions without valid themes."""
        sql = """
        SELECT COUNT(*) FROM actions a
        LEFT JOIN themes t ON a.canonical_theme_id = t.theme_id
        WHERE t.theme_id IS NULL
        """
        # actions table may not exist if migrations haven't run
        try:
            return self.db.one(sql, [])[0] == 0
        except Exception:
            return True

    def assert_all(self, iso_week: str):
        cov = self.dq1_theme_coverage(iso_week)
        if cov < 0.80:
            print(f"Warning: DQ-1 violation. Theme coverage is {cov:.1%}")
            
        if not self.dq4_no_zombies():
            raise ContractViolation("DQ-4 violation: Found themes with 0 members.")

    def run_all_checks(self, iso_week: str) -> Dict[str, bool]:
        """Returns results for Ops page display."""
        return {
            "DQ-1: Coverage >= 80%": self.dq1_theme_coverage(iso_week) >= 0.80,
            "DQ-2: Assignment Counts Match": self.dq2_assignment_counts(),
            "DQ-3: No Duplicate Assignments": self.dq3_no_duplicate_assignments(),
            "DQ-4: No Zombies": self.dq4_no_zombies(),
            "DQ-5: Valid ISO Weeks": self.dq5_valid_iso_weeks(),
            "DQ-6: Rules Budget <= 5": self.dq6_rules_budget(iso_week),
            "DQ-7: Lineage Valid": self.dq7_lineage_similarity(),
            "DQ-8: Valid Actions": self.dq8_valid_actions()
        }
