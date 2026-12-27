import datetime as dt

import numpy as np
import pytest

from features import FEATURES, build_features, is_holiday, to_vector


def make_counts():
    # 90 days; total count on day k (0 = oldest) is k, theft = 1 per day, domestic = 2 per day
    counts = np.zeros((90, 7))
    counts[:, 0] = np.arange(90)
    counts[:, 1] = 1
    counts[:, 6] = 2
    return counts


def test_history_features_by_hand():
    f = build_features(make_counts(), dt.date(2026, 11, 24))   # a Tuesday
    assert f["lag_1"] == 89 and f["lag_7"] == 83
    assert f["sum_7"] == sum(range(83, 90))
    assert f["sum_30"] == sum(range(60, 90))
    assert f["sum_90"] == sum(range(90))
    assert f["trend_7_30"] == pytest.approx((f["sum_7"] / 7) / (f["sum_30"] / 30))
    assert f["share_theft"] == pytest.approx(30 / f["sum_30"])
    assert f["share_domestic"] == pytest.approx(60 / f["sum_30"])
    assert f["share_battery"] == 0


def test_time_features():
    f = build_features(make_counts(), dt.date(2026, 11, 29))   # Sunday
    assert (f["dow"], f["is_weekend"], f["month"], f["day_of_year"], f["covid"]) == (6, 1, 11, 333, 0)
    assert build_features(make_counts(), dt.date(2020, 4, 1))["covid"] == 1


def test_empty_area_defaults():
    f = build_features(np.zeros((90, 7)), dt.date(2026, 1, 5))
    assert f["trend_7_30"] == 1.0 and f["share_theft"] == 0.0


def test_holidays_match_pandas_calendar():
    for d in ["2026-01-01", "2026-01-19", "2026-02-16", "2026-05-25", "2026-06-19", "2026-07-03",
              "2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26", "2026-12-25", "2021-12-31", "2027-12-24"]:
        assert is_holiday(dt.date.fromisoformat(d)), d
    for d in ["2026-07-04", "2026-11-24", "2020-06-19"]:
        assert not is_holiday(dt.date.fromisoformat(d)), d


def test_needs_90_days():
    with pytest.raises(ValueError):
        build_features(np.zeros((89, 7)), dt.date(2026, 1, 5))


def test_vector_order():
    v = to_vector(build_features(make_counts(), dt.date(2026, 11, 24)))
    assert len(v) == len(FEATURES) == 18
