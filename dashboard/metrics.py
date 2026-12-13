"""Metric layer computing M-01 to M-24 safely (design §5)."""
from typing import List, Dict
from dashboard.db import ReadOnlyDB
from dashboard.guards import guard_pct, Guarded, GuardState

class Metrics:
    def __init__(self, db: ReadOnlyDB):
        self.db = db

    def m01_volume(self, iso_week: str) -> int:
        """M-01: reviews_admitted_w (admitted volume)."""
        row = self.db.one("SELECT admitted_volume FROM v_weekly_volume WHERE iso_week = ?", [iso_week])
        return row[0] if row else 0

    def m04_health(self, iso_week: str) -> Guarded[float]:
        """M-04: health_w (%(rating >= 4) - %(rating <= 2)). Returns [-100, 100]."""
        # Exclude null ratings.
        sql = """
        SELECT 
            COUNT(*) as n,
            SUM(CASE WHEN rating >= 4 THEN 1 ELSE 0 END) as p,
            SUM(CASE WHEN rating <= 2 THEN 1 ELSE 0 END) as d
        FROM reviews
        WHERE iso_week = ? AND rating IS NOT NULL AND source IN ('app_store_in', 'play_store_in')
        """
        row = self.db.one(sql, [iso_week])
        if not row or row['n'] == 0:
            return Guarded(GuardState.UNRATED, why="no rated reviews")
        n, p, d = row['n'], row['p'], row['d']
        pct = guard_pct((p - d) * 100.0, n)
        return pct

    def m06_avg_rating(self, iso_week: str) -> Guarded[float]:
        """M-06: avg_rating_w"""
        row = self.db.one("SELECT average_rating, rated_volume FROM v_weekly_health WHERE iso_week = ?", [iso_week])
        if not row or row['rated_volume'] == 0:
            return Guarded(GuardState.UNRATED, why="no rated reviews")
        return Guarded(GuardState.OK, row['average_rating'])

    def _lineage_theme_ids(self, theme_id: str) -> List[str]:
        """All theme_ids sharing this theme's canonical lineage (each weekly run
        mints a fresh theme_id for the same label, so cross-week metrics must
        follow the lineage). Falls back to the id itself when unlinked."""
        rows = self.db.query(
            """
            SELECT tl2.theme_id
            FROM theme_lineage tl1
            JOIN theme_lineage tl2 ON tl2.canonical_theme_id = tl1.canonical_theme_id
            WHERE tl1.theme_id = ?
            """,
            [theme_id],
        )
        ids = [r["theme_id"] for r in rows]
        return ids if ids else [theme_id]

    def m08_theme_share(self, theme_id: str, iso_week: str) -> Guarded[float]:
        """M-08: share_t_w (theme share of weekly admitted volume)."""
        vol = self.m01_volume(iso_week)
        ids = self._lineage_theme_ids(theme_id)
        row = self.db.one(
            "SELECT COUNT(DISTINCT review_id) FROM v_theme_week "
            f"WHERE iso_week = ? AND theme_id IN ({','.join(['?'] * len(ids))})",
            [iso_week, *ids],
        )
        t_vol = row[0] if row else 0
        return guard_pct(t_vol * 100.0, vol)

    def m09_theme_severity(self, theme_id: str, iso_week: str) -> Guarded[float]:
        """M-09: severity_t_w = (5 - avg_rating) / 4, clamped to [0, 1]."""
        ids = self._lineage_theme_ids(theme_id)
        sql = f"""
        SELECT COUNT(r.rating) as n, AVG(r.rating) as avg_r
        FROM v_theme_week tw
        JOIN reviews r ON tw.review_id = r.review_id
        WHERE tw.iso_week = ? AND r.rating IS NOT NULL
          AND tw.theme_id IN ({','.join(['?'] * len(ids))})
        """
        row = self.db.one(sql, [iso_week, *ids])
        if not row or row['n'] == 0:
            return Guarded(GuardState.UNRATED, why="no rated members")
        sev = (5.0 - row['avg_r']) / 4.0
        return Guarded(GuardState.OK, max(0.0, min(1.0, sev)))

    def _get_prior_valid_weeks(self, iso_week: str, n: int = 4) -> List[str]:
        sql = """
        SELECT vw.iso_week, vw.admitted_volume, cr.low_signal 
        FROM v_weekly_volume vw
        LEFT JOIN v_canonical_run cr ON vw.iso_week = cr.iso_week
        WHERE vw.iso_week < ? 
        ORDER BY vw.iso_week DESC
        """
        rows = self.db.query(sql, [iso_week])
        valid_weeks = []
        for r in rows:
            is_low = (r['low_signal'] == 1) or (r['admitted_volume'] < 30)
            if not is_low:
                valid_weeks.append(r['iso_week'])
            if len(valid_weeks) == n:
                break
        return valid_weeks

    def m10_theme_trend(self, theme_id: str, current_week: str) -> Guarded[float]:
        """M-10: trend_t_w (share / mean(prior 4 weeks share)). Clamped."""
        ids = self._lineage_theme_ids(theme_id)
        sql_prior = f"""
        SELECT iso_week FROM v_theme_week
        WHERE iso_week < ? AND theme_id IN ({','.join(['?'] * len(ids))})
        GROUP BY iso_week
        ORDER BY iso_week DESC LIMIT 4
        """
        prior_rows = self.db.query(sql_prior, [current_week, *ids])
        if len(prior_rows) < 2:
            return Guarded(GuardState.OK, 1.0) # New theme
            
        prior_weeks = [r['iso_week'] for r in prior_rows]
        shares = []
        for w in prior_weeks:
            s = self.m08_theme_share(theme_id, w)
            if s and s.state == GuardState.OK:
                shares.append(s.value)
                
        if not shares or sum(shares) == 0:
             return Guarded(GuardState.OK, 1.0)
             
        mean_prior = sum(shares) / len(shares)
        curr_s = self.m08_theme_share(theme_id, current_week)
        curr_val = curr_s.value if (curr_s and curr_s.state == GuardState.OK) else 0.0
        
        trend = curr_val / mean_prior
        return Guarded(GuardState.OK, max(0.25, min(4.0, trend)))

    def m11_theme_priority(self, theme_id: str, iso_week: str) -> Guarded[float]:
        """M-11: priority_t_w = M08 * M09 * M10."""
        s = self.m08_theme_share(theme_id, iso_week)
        sev = self.m09_theme_severity(theme_id, iso_week)
        tr = self.m10_theme_trend(theme_id, iso_week)
        
        if not s or not sev or not tr:
            return Guarded(GuardState.UNRATED, why="missing component")
            
        p = s.value * sev.value * tr.value
        return Guarded(GuardState.OK, p)

    def m12_theme_age(self, theme_id: str, iso_week: str) -> Guarded[int]:
        """M-12: theme age (weeks since first_seen_week)."""
        row = self.db.one("SELECT first_seen_week FROM theme_lineage WHERE theme_id = ?", [theme_id])
        if not row:
            return Guarded(GuardState.NOT_RECORDED)
        first = row['first_seen_week']
        from datetime import datetime
        try:
            d1 = datetime.strptime(first + '-1', "%G-W%V-%u")
            d2 = datetime.strptime(iso_week + '-1', "%G-W%V-%u")
            weeks = (d2 - d1).days // 7
            return Guarded(GuardState.OK, max(0, weeks))
        except ValueError:
            return Guarded(GuardState.OK, 0)
        
    def m01b_volume_baseline(self, iso_week: str) -> Guarded[int]:
        """M-01b: 4-week median volume."""
        valid_weeks = self._get_prior_valid_weeks(iso_week, 4)
        if len(valid_weeks) < 4:
            return Guarded(GuardState.NOT_RECORDED, why="no qualifying baseline")
            
        sql = "SELECT admitted_volume FROM v_weekly_volume WHERE iso_week IN ({seq})".format(
            seq=','.join(['?']*len(valid_weeks))
        )
        rows = self.db.query(sql, valid_weeks)
        vols = sorted([r['admitted_volume'] for r in rows])
        med = (vols[1] + vols[2]) / 2.0 if len(vols) == 4 else vols[0]
        return Guarded(GuardState.OK, int(med))
        
    def m23_source_coverage(self, iso_week: str) -> Guarded[int]:
        """M-23: missing source weeks."""
        sql = "SELECT iso_week FROM v_weekly_volume WHERE iso_week <= ? ORDER BY iso_week DESC LIMIT 10"
        rows = self.db.query(sql, [iso_week])
        missing_count = 0
        for r in rows:
            w = r['iso_week']
            ps = self.db.one("SELECT COUNT(*) as n FROM reviews WHERE iso_week = ? AND source = 'play_store_in'", [w])
            pf = self.db.one("SELECT 1 FROM runs r JOIN artifacts a ON r.run_id = a.run_id WHERE r.iso_week = ? AND a.artifact_type = 'run_meta' AND a.content LIKE '%\"play_failed\": true%'", [w])
            
            if (not ps or ps['n'] == 0) or pf:
                missing_count += 1
            else:
                break
                
        return Guarded(GuardState.OK, missing_count)

    def m14_version_rating(self, version: str, iso_week: str) -> Guarded[float]:
        """M-14: avg rating for version."""
        sql = """
        SELECT COUNT(rating) as n, AVG(rating) as avg_r
        FROM reviews
        WHERE app_version = ? AND iso_week = ? AND rating IS NOT NULL
        """
        row = self.db.one(sql, [version, iso_week])
        if not row or row['n'] < 20:
            return Guarded(GuardState.UNRATED, why="N < 20")
        return Guarded(GuardState.OK, float(row['avg_r']))

    def m15_release_verdict(self, version: str, iso_week: str) -> Guarded[str]:
        """M-15: verdict for version (improved, regressed, neutral)."""
        m14 = self.m14_version_rating(version, iso_week)
        if m14.state != GuardState.OK:
            return Guarded(GuardState.UNRATED, why="too early")
            
        fs = self.db.one("SELECT MIN(iso_week) as fsw FROM reviews WHERE app_version = ?", [version])
        if not fs or not fs['fsw']:
            return Guarded(GuardState.UNRATED, why="no history")
        
        fsw = fs['fsw']
        valid_weeks = self._get_prior_valid_weeks(fsw, 4)
        if len(valid_weeks) < 4:
             return Guarded(GuardState.UNRATED, why="too early")
             
        sql = "SELECT COUNT(rating) as n, AVG(rating) as avg_r FROM reviews WHERE iso_week IN ({seq}) AND rating IS NOT NULL".format(
            seq=','.join(['?']*len(valid_weeks))
        )
        row = self.db.query(sql, valid_weeks)
        if not row or row[0]['n'] < 20:
            return Guarded(GuardState.UNRATED, why="baseline N < 20")
            
        baseline_avg = float(row[0]['avg_r'])
        delta = m14.value - baseline_avg
        
        if delta >= 0.2:
            return Guarded(GuardState.OK, "improved")
        elif delta <= -0.4:
            return Guarded(GuardState.OK, "regressed")
        else:
            return Guarded(GuardState.OK, "neutral")

    def get_versions(self, iso_week: str) -> List[Dict]:
        """Returns versions ordered by first_seen_week descending."""
        sql = """
        SELECT app_version as version, MIN(iso_week) as first_seen, COUNT(*) as n
        FROM reviews
        WHERE app_version IS NOT NULL AND iso_week <= ?
        GROUP BY app_version
        ORDER BY first_seen DESC
        """
        rows = self.db.query(sql, [iso_week])
        return [dict(r) for r in rows]

    def m16_version_diverging(self, version: str, iso_week: str) -> Guarded[List[Dict]]:
        """M-16: diverging bar data for version vs previous."""
        sql = """
        SELECT tw.theme_id, tw.label, COUNT(*) as n
        FROM v_theme_week tw
        JOIN reviews r ON tw.review_id = r.review_id
        WHERE r.app_version = ? AND tw.iso_week = ?
        GROUP BY tw.theme_id
        HAVING n >= 5
        """
        rows = self.db.query(sql, [version, iso_week])
        
        v_tot_sql = "SELECT COUNT(*) as tot FROM reviews WHERE app_version = ? AND iso_week = ?"
        v_tot = self.db.one(v_tot_sql, [version, iso_week])
        v_vol = v_tot['tot'] if v_tot and v_tot['tot'] > 0 else 1
        
        res = []
        for r in rows:
            v_share = r['n'] / v_vol
            o_share = self.m08_theme_share(r['theme_id'], iso_week)
            if o_share and o_share.state == GuardState.OK and o_share.value > 0:
                diff = (v_share * 100.0) - o_share.value
                res.append({"metric": r['label'], "diff": round(diff, 1)})
        return Guarded(GuardState.OK, res)

    def m17_version_uptake(self, version: str, iso_week: str) -> Guarded[float]:
        """M-17: version uptake %."""
        vol = self.m01_volume(iso_week)
        if vol == 0:
            return Guarded(GuardState.UNRATED)
        sql = "SELECT COUNT(*) as n FROM reviews WHERE app_version = ? AND iso_week = ?"
        row = self.db.one(sql, [version, iso_week])
        return Guarded(GuardState.OK, (row['n'] / vol) * 100.0)

    def m18_version_cohort(self, version: str, iso_week: str) -> Guarded[List[Dict]]:
        """M-18: version cohort trend."""
        sql = """
        SELECT iso_week, AVG(rating) as avg_r, COUNT(rating) as n
        FROM reviews
        WHERE app_version = ? AND iso_week <= ? AND rating IS NOT NULL
        GROUP BY iso_week
        ORDER BY iso_week
        """
        rows = self.db.query(sql, [version, iso_week])
        res = []
        for r in rows:
            if r['n'] >= 20:
                res.append({"week": r['iso_week'], "rating": round(r['avg_r'], 2)})
        return Guarded(GuardState.OK, res)

    def version_source_coverage(self, version: str, iso_week: str) -> str:
        """Helper to format source coverage % for the Releases table."""
        sql = "SELECT source, COUNT(*) as n FROM reviews WHERE app_version = ? AND iso_week <= ? GROUP BY source"
        rows = self.db.query(sql, [version, iso_week])
        total = sum(r['n'] for r in rows)
        if total == 0:
            return "0%"
            
        splits = []
        for r in sorted(rows, key=lambda x: x['source']):
            pct = int((r['n'] / total) * 100)
            name = "iOS" if "app_store" in r['source'] else "Play" if "play_store" in r['source'] else r['source']
            splits.append(f"{name} {pct}%")
        return " / ".join(splits)

    def m02_volume_filtered(self, iso_week: str) -> Guarded[int]:
        """M-02: Number of reviews filtered out before admission.

        Weekly attribution needs the audit's run_id; audits from legacy
        ingests (run_id NULL) can only be reported as an all-time total,
        flagged via why="all-time".
        """
        sql = """
        SELECT COUNT(*)
        FROM filter_audit fa
        JOIN runs r ON fa.run_id = r.run_id
        WHERE r.iso_week = ?
        """
        row = self.db.one(sql, [iso_week])
        if row and row[0]:
            return Guarded(GuardState.OK, row[0])
        total = self.db.one("SELECT COUNT(*) FROM filter_audit")
        if total and total[0]:
            return Guarded(GuardState.OK, total[0], why="all-time")
        return Guarded(GuardState.OK, 0)

    def m07_star_share(self, iso_week: str) -> Guarded[Dict[int, float]]:
        """M-07: Share of each star rating (1-5) as percentage of rated volume."""
        sql = """
        SELECT rating, COUNT(*) as cnt
        FROM reviews
        WHERE iso_week = ? AND rating IS NOT NULL AND source IN ('app_store_in', 'play_store_in')
        GROUP BY rating
        """
        rows = self.db.query(sql, [iso_week])
        total = sum(row['cnt'] for row in rows)
        if total == 0:
            return Guarded(GuardState.UNRATED, why="no rated reviews")
        
        shares = {i: 0.0 for i in range(1, 6)}
        for row in rows:
            if 1 <= row['rating'] <= 5:
                shares[row['rating']] = (row['cnt'] / total) * 100.0
        return Guarded(GuardState.OK, shares)

    def m20_filter_audit(self, iso_week: str) -> Guarded[List[Dict]]:
        """M-20: Breakdown of filter reasons for the week.

        Falls back to the all-time breakdown (why="all-time") when audits
        carry no run linkage — legacy ingests stored run_id as NULL, so
        per-week attribution is impossible for them.
        """
        sql = """
        SELECT fa.reason, COUNT(*) as cnt
        FROM filter_audit fa
        JOIN runs r ON fa.run_id = r.run_id
        WHERE r.iso_week = ?
        GROUP BY fa.reason
        ORDER BY cnt DESC
        """
        rows = self.db.query(sql, [iso_week])
        if rows:
            return Guarded(GuardState.OK, [dict(r) for r in rows])
        rows = self.db.query(
            "SELECT reason, COUNT(*) as cnt FROM filter_audit GROUP BY reason ORDER BY cnt DESC"
        )
        if rows:
            return Guarded(GuardState.OK, [dict(r) for r in rows], why="all-time")
        return Guarded(GuardState.OK, [])

    def m21_scrub_trend(self, iso_week: str) -> Guarded[Dict]:
        """M-21: Scrub trend from scrub_report artifact."""
        sql = """
        SELECT a.content 
        FROM artifacts a
        JOIN v_canonical_run cr ON a.run_id = cr.run_id
        WHERE cr.iso_week = ? AND a.artifact_type = 'scrub_report'
        """
        row = self.db.one(sql, [iso_week])
        if not row or not row['content']:
            return Guarded(GuardState.NOT_RECORDED, why="no scrub report")
        import json
        try:
            data = json.loads(row['content'])
            return Guarded(GuardState.OK, data)
        except json.JSONDecodeError:
            return Guarded(GuardState.NOT_RECORDED, why="invalid json")

    def m22_groq_gauges(self, iso_week: str) -> Guarded[Dict]:
        """M-22: LLM usage gauges (TPM, TPD)."""
        # This is a naive sum for the whole table for now as we don't have week bounds easily in llm_usage ts
        # but we can return total tokens and requests
        sql = "SELECT SUM(tokens_used) as tokens, SUM(request_count) as reqs FROM llm_usage"
        row = self.db.one(sql, [])
        if not row or row['tokens'] is None:
            return Guarded(GuardState.NOT_RECORDED)
        return Guarded(GuardState.OK, {"tokens": row['tokens'], "requests": row['reqs']})

    def m24_mcp_history(self) -> Guarded[List[Dict]]:
        """M-24: MCP publish history, derived from pipeline run summaries."""
        rows = self.db.query(
            """
            SELECT r.iso_week, r.timestamp, a.content
            FROM artifacts a
            JOIN runs r ON a.run_id = r.run_id
            WHERE a.artifact_type = 'run_summary'
            ORDER BY r.timestamp DESC LIMIT 20
            """
        )
        history = []
        for r in rows:
            content = r["content"] or ""
            doc_ok = "Doc ID:" in content and "Doc ID: None" not in content
            email_ok = "message_id" in content
            history.append(
                {
                    "week": r["iso_week"],
                    "published_at": r["timestamp"],
                    "doc export": "✓" if doc_ok else "—",
                    "email": "✓" if email_ok else "—",
                }
            )
        return Guarded(GuardState.OK, history)

    def get_theme_trend_history(self, theme_id: str, current_week: str, weeks: int = 8) -> List[Dict]:
        """Helper for Payoff chart: returns M-08 and M-09 history for a theme."""
        sql = """
        SELECT iso_week 
        FROM v_weekly_volume 
        WHERE iso_week <= ? 
        ORDER BY iso_week DESC LIMIT ?
        """
        rows = self.db.query(sql, [current_week, weeks])
        history = []
        valid_weeks = sorted([r['iso_week'] for r in rows])
        for w in valid_weeks:
            sh = self.m08_theme_share(theme_id, w)
            sev = self.m09_theme_severity(theme_id, w)
            history.append({
                "week": w,
                "share": sh.value if (sh and sh.state == GuardState.OK) else 0.0,
                "severity": sev.value if (sev and sev.state == GuardState.OK) else 0.0
            })
        return history
