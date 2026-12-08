"""Boundary tests for the vectorized change check and GA4 active flag (2026-12-08)."""

import numpy as np
import pandas as pd

from data import CHANGE_RATIO, CHANGE_WINDOW_DAYS, MIN_BASELINE_DAYS, FileReport, _changes
from test_data import fixture_frames, run


def apps(days, values):
    dates = pd.Timestamp("2025-01-01") + pd.to_timedelta(days, unit="D")
    return pd.DataFrame({"date": dates, "course_id": "C1", "term_id": "T1",
                         "applications": pd.array(values, dtype="Int64")})


def spikes(frame):
    report = FileReport("applications_daily.csv", len(frame), [], [])
    _changes({"applications_daily.csv": frame}, {"applications_daily.csv": report})
    return [w for w in report.warnings if w.startswith("急変")]


def reference(frame):
    """The pre-vectorization per-day slicing, kept as the oracle."""
    daily = frame.set_index("date").applications.sort_index()
    out = []
    for day, value in daily.items():
        nb = daily[(daily.index >= day - pd.Timedelta(days=CHANGE_WINDOW_DAYS)) &
                   (daily.index <= day + pd.Timedelta(days=CHANGE_WINDOW_DAYS)) & (daily.index != day)]
        if sum(nb.index < day) < MIN_BASELINE_DAYS or sum(nb.index > day) < MIN_BASELINE_DAYS:
            continue
        base = float(nb.median())
        if base > 0 and (value >= base * CHANGE_RATIO or value * CHANGE_RATIO <= base):
            out.append(f"急変: {day.date()} term_id=T1 applications={value} 周辺中央値={base:g}")
    return out


def test_single_day_series_has_no_spike():
    assert spikes(apps([0], [100])) == []


def test_exactly_min_baseline_each_side_is_judged():
    days = [0, 1, 2, 3, 4, 5, 6]          # 3 before and 3 after day 3
    frame = apps(days, [10, 10, 10, 100, 10, 10, 10])
    assert spikes(frame) == ["急変: 2025-01-04 term_id=T1 applications=100 周辺中央値=10"]


def test_one_short_of_min_baseline_is_not_judged():
    frame = apps([0, 1, 2, 3, 4, 5], [10, 10, 100, 10, 10, 10])   # only 2 before day 2
    assert spikes(frame) == []


def test_gap_longer_than_window_splits_baseline():
    days = [0, 1, 2, 3] + [3 + CHANGE_WINDOW_DAYS + 5 + i for i in range(4)]
    frame = apps(days, [10, 10, 10, 100, 100, 10, 10, 10])
    assert spikes(frame) == reference(frame) == []


def test_random_series_match_reference():
    rng = np.random.default_rng(20261208)
    for _ in range(300):
        days = np.sort(rng.choice(90, size=rng.integers(1, 60), replace=False))
        frame = apps(days, rng.integers(0, 500, len(days)))
        assert spikes(frame) == reference(frame)


def test_ga4_active_flag_matches_per_row_reference(tmp_path):
    frames, _ = run(tmp_path, fixture_frames(30))
    ga, master = frames["ga4_daily.csv"], frames["course_master.csv"]
    expected = [any(p == lp and s <= d <= e for lp, s, e in
                    master[["landing_page", "recruitment_start", "recruitment_end"]].itertuples(index=False))
                for p, d in zip(ga.landingPage, ga.date)]
    assert ga["_active"].dtype == bool
    assert ga["_active"].tolist() == expected
    assert 0 < sum(expected) < len(expected)   # both in- and out-of-period rows exist
