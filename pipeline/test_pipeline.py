"""Run: app/backend/.venv/bin/python -m pytest -q pipeline"""
import datetime as dt

import numpy as np

from common import FEATURES, feature_table, horizon, scores, top
from evaluate import judge
from features import build_features, to_vector
from records import prediction_docs
from train import verdict_for

START = dt.date(2026, 1, 1)


def fake_counts(days=130):
    rng = np.random.default_rng(3)
    types = rng.poisson(1.5, (77, days, 6))
    return np.concatenate([types.sum(axis=2, keepdims=True), types], axis=2).astype(float)


def test_fast_features_equal_the_app_features():
    counts = fake_counts()
    counts[4, 60:] = 0                                      # an area without crimes: the "no division by zero" cases
    X = feature_table(counts, START)
    assert np.isnan(X[:, :90]).all() and not np.isnan(X[:, 90:]).any()
    for area in (0, 4, 76):
        for i in (90, 101, 129):
            day = START + dt.timedelta(days=i)
            np.testing.assert_allclose(X[area, i], to_vector(build_features(counts[area, i - 90:i], day), FEATURES), atol=1e-12)


def test_features_never_use_the_predicted_day():
    a, b = fake_counts(), fake_counts()
    b[:, 100:] = 999
    np.testing.assert_array_equal(feature_table(a, START)[:, :101], feature_table(b, START)[:, :101])


def test_simple_rules_use_only_known_days():
    counts, origin = fake_counts(), START + dt.timedelta(days=99)
    names = {a: str(a) for a in range(1, 78)}
    for ahead in (1, 7, 8, 20):
        day = origin + dt.timedelta(days=ahead)
        _, d = next(prediction_docs("simulated", "m", np.arange(77.0), day, origin, counts, START, names))
        i = 99 + ahead
        while i > 99:
            i -= 7                                          # last known day with the same weekday
        assert d["lastweek"] == counts[0, i, 0] and d["mean28"] == round(counts[0, 72:100, 0].mean(), 4) and d["days_ahead"] == ahead
        assert d["abs_error"] == abs(0 - counts[0, 99 + ahead, 0])


def test_scores_and_top():
    x = np.arange(77.0)[:, None]
    assert scores(x, x) == {"mae": 0.0, "rmse": 0.0, "top10_hit_rate": 1.0}
    assert top(np.zeros(77)).nonzero()[0].tolist() == list(range(10))       # ties: lower area number first
    assert [horizon(d) for d in (1, 7, 8, 30, 45)] == ["1 day", "2-7 days", "8-14 days", "15-30 days", "31-45 days"]


def test_alert_rules():
    assert judge({"mae": 2.40}, {"mae": 2.45}) == []
    assert len(judge({"mae": 2.70}, {"mae": 2.80})) == 1            # above the limit
    assert len(judge({"mae": 2.46}, {"mae": 2.45})) == 1            # the simple average wins
    assert len(judge({"mae": 2.90}, {"mae": 2.45})) == 2


def test_verdict_ignores_differences_under_one_percent():
    assert "no need to switch" in verdict_for(0.19) and "no need to switch" in verdict_for(-0.5)
    assert "use the new" in verdict_for(3) and "keep the current" in verdict_for(-3)
