"""The Trends page's tested patterns, on synthetic data with known answers."""
import numpy as np
import pytest
import pandas as pd

from dashboard.insights import (
    complaint_rates, directions, holm, market_hours, market_open, move_together, stars_lost,
)

WEEKS = [f"2026-W{w:02d}" for w in range(20, 40)]


def test_market_open_uses_ist_weekdays():
    s = pd.Series(["2026-12-07T04:00:00",   # Mon 09:30 IST: open
                   "2026-12-07T10:30:00",   # Mon 16:00 IST: closed
                   "2026-12-12T05:00:00"])  # Sat 10:30 IST: closed
    assert market_open(s).tolist() == [True, False, False]


def test_holm_is_monotone_and_capped():
    assert holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert holm([0.9, 0.8]) == [1.0, 1.0]   # 2 × 0.8 caps at 1


def _reviews(rng, open_complaint=0.5, closed_complaint=0.3, n=60):
    rows = []
    for w in WEEKS:
        monday = pd.Timestamp.fromisocalendar(2026, int(w[-2:]), 1)
        for i in range(n):
            is_open = i % 2 == 0
            # open: Tue 05:00 UTC (10:30 IST); closed: Tue 16:00 UTC (21:30 IST)
            t = monday + pd.Timedelta(days=1, hours=5 if is_open else 16)
            bad = rng.random() < (open_complaint if is_open else closed_complaint)
            rows.append({"review_id": f"{w}-{i}", "iso_week": w, "rating": 1 if bad else 5,
                         "review_date": t.isoformat()})
    return pd.DataFrame(rows)


def test_market_hours_effect_found_and_absent():
    rng = np.random.default_rng(0)
    m = market_hours(_reviews(rng))
    assert m.significant and m.share_open > m.share_closed and m.weeks == len(WEEKS)
    flat = market_hours(_reviews(rng, 0.4, 0.4))
    assert not flat.significant


def test_stars_lost_ranks_harsh_common_complaints_first():
    reviews = pd.DataFrame({"review_id": list("abcdef"), "iso_week": "2026-W30",
                            "rating": [1, 1, 2, 5, 5, 5], "review_date": "2026-07-21T05:00:00"})
    themes = pd.DataFrame({"review_id": list("abcd"), "label": ["Support", "Support", "Fees", "Fees"]})
    lost = stars_lost(reviews, themes)
    assert [s.theme for s in lost] == ["Support", "Fees"]
    assert lost[0].stars > lost[1].stars > 0


def _rates_frame(rising_slope=0.5, noise=0.2, seed=1):
    rng = np.random.default_rng(seed)
    x = np.arange(len(WEEKS))
    shared = rng.normal(0, 1, len(WEEKS))
    return pd.DataFrame({
        "Rising": 5 + rising_slope * x + rng.normal(0, noise, len(x)),
        "Flat": 8 + rng.normal(0, 1, len(x)),
        "Linked A": 4 + shared * 2,
        "Linked B": 6 + shared * 2 + rng.normal(0, 0.2, len(x)),
    }, index=WEEKS)


def test_directions_flag_only_the_real_trend():
    d = {x.theme: x for x in directions(_rates_frame())}
    assert d["Rising"].significant and d["Rising"].per_week > 0
    assert not d["Flat"].significant


def test_move_together_finds_linked_pair_only():
    pairs = move_together(_rates_frame())
    assert [(p.a, p.b) for p in pairs] == [("Linked A", "Linked B")]


def test_complaint_rates_per_100_reviews():
    reviews = pd.DataFrame({"review_id": ["a", "b", "c", "d"], "iso_week": ["2026-W30"] * 2 + ["2026-W31"] * 2,
                            "rating": [1, 5, 2, 2], "review_date": "2026-07-21T05:00:00"})
    themes = pd.DataFrame({"review_id": ["a", "c", "d"], "label": ["Fees", "Fees", "Unthemed"]})
    rates = complaint_rates(reviews, themes, ["2026-W30", "2026-W31"])
    assert rates["Fees"].tolist() == [50.0, 50.0] and "Unthemed" not in rates


def test_themes_worth_charting_picks_divergence_then_spike():
    from dashboard.insights import themes_worth_charting
    x = np.arange(len(WEEKS))
    spiky = np.full(len(x), 5.0)
    spiky[10] = 20
    rates = pd.DataFrame({"Up": 3 + 0.5 * x, "Down": 15 - 0.5 * x, "Spiky": spiky,
                          "Big flat": np.full(len(x), 12.0), "Tiny": np.full(len(x), 0.5)}, index=WEEKS)
    picks = themes_worth_charting(rates)
    assert [(p.theme, p.why) for p in picks] == [
        ("Up", "rose the most"), ("Down", "fell the most"), ("Spiky", "had the sharpest spike")]
