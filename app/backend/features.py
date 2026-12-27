"""The 18 features of the notebook (cell 45), computed for one target day from daily counts.

counts: array (n_days, 7) for ONE area, columns COUNT_COLUMNS, one row per day with zero days filled,
ending on the day BEFORE the target day. At least 90 rows are needed.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

import numpy as np

COUNT_COLUMNS = ["count", "n_theft", "n_battery", "n_criminal_damage", "n_narcotics", "n_assault", "n_domestic"]
TYPE_LIST = ["THEFT", "BATTERY", "CRIMINAL DAMAGE", "NARCOTICS", "ASSAULT"]
SHARE_FEATURES = ["share_theft", "share_battery", "share_criminal_damage", "share_narcotics", "share_assault", "share_domestic"]
FEATURES = (["dow", "month", "day_of_year", "is_weekend", "is_holiday",
             "lag_1", "lag_7", "sum_7", "sum_30", "sum_90", "trend_7_30"] + SHARE_FEATURES + ["covid"])
COVID_START, COVID_END = dt.date(2020, 3, 1), dt.date(2021, 6, 30)
HISTORY_DAYS = 90


def _nth_weekday(year, month, weekday, n):
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(weekday - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def _last_weekday(year, month, weekday):
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d):
    """pandas nearest_workday: Saturday -> Friday, Sunday -> Monday."""
    if d.weekday() == 5:
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def us_federal_holidays(year: int) -> frozenset:
    """Same rules as pandas USFederalHolidayCalendar (used by the notebook)."""
    days = {
        _observed(dt.date(year, 1, 1)),
        _nth_weekday(year, 1, 0, 3),      # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),      # Presidents Day
        _last_weekday(year, 5, 0),        # Memorial Day
        _observed(dt.date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),      # Labor Day
        _nth_weekday(year, 10, 0, 2),     # Columbus Day
        _observed(dt.date(year, 11, 11)),
        _nth_weekday(year, 11, 3, 4),     # Thanksgiving
        _observed(dt.date(year, 12, 25)),
    }
    if year >= 2021:
        days.add(_observed(dt.date(year, 6, 19)))   # Juneteenth
    return frozenset(days)


def is_holiday(d: dt.date) -> bool:
    # New Year's Day of next year can be observed on 31 December
    return d in us_federal_holidays(d.year) or d in us_federal_holidays(d.year + 1)


def time_features(day: dt.date) -> dict:
    dow = day.weekday()   # Monday 0 ... Sunday 6, same as monday_first() in the notebook
    return {
        "dow": dow,
        "month": day.month,
        "day_of_year": day.timetuple().tm_yday,
        "is_weekend": int(dow >= 5),
        "is_holiday": int(is_holiday(day)),
        "covid": int(COVID_START <= day <= COVID_END),
    }


def history_features(counts: np.ndarray) -> dict:
    counts = np.asarray(counts, dtype=np.float64)
    if counts.shape[0] < HISTORY_DAYS:
        raise ValueError(f"need {HISTORY_DAYS} days of history, got {counts.shape[0]}")
    c = counts[:, 0]
    sum_7, sum_30, sum_90 = c[-7:].sum(), c[-30:].sum(), c[-90:].sum()
    out = {
        "lag_1": c[-1],
        "lag_7": c[-7],
        "sum_7": sum_7,
        "sum_30": sum_30,
        "sum_90": sum_90,
        "trend_7_30": (sum_7 / 7) / (sum_30 / 30) if sum_30 > 0 else 1.0,
    }
    type_30 = counts[-30:, 1:].sum(axis=0)
    for name, total in zip(SHARE_FEATURES, type_30):
        out[name] = total / sum_30 if sum_30 > 0 else 0.0
    return out


def build_features(counts: np.ndarray, day: dt.date) -> dict:
    return {**time_features(day), **history_features(counts)}


def to_vector(features: dict, order: list[str] = FEATURES) -> np.ndarray:
    return np.array([float(features[name]) for name in order])
