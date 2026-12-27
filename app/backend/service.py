"""Puts the model and the data together: backtest predictions, next-day and rolling forecasts."""
from __future__ import annotations

import datetime as dt
import io
import json
import threading

import numpy as np

from data_source import CrimeData, N_AREAS
from features import HISTORY_DAYS, SHARE_FEATURES, build_features, to_vector
from forest import SparkForest

USUAL_DAYS = 28            # "usual" = average of this many days before the forecast
MAX_AHEAD = 45   # days after the last complete day that can be projected (data is 7-10 days late, so this covers a month from today)


class Forecaster:
    def __init__(self, model: SparkForest, data: CrimeData, on_rebuild=None, find_saved=None):
        self.model = model
        self.data = data
        self.lock = threading.Lock()
        self._version = -1
        self.pred: np.ndarray | None = None       # (77, n_days + 1): one-day-ahead prediction for each day, NaN without history
        self.feats: list[list[dict]] = []         # [day_index][area] features (only for days with predictions)
        self.first_index = HISTORY_DAYS
        self.on_rebuild = on_rebuild
        self.find_saved = find_saved              # online: returns the bytes of a result computed earlier, or None

    def _rebuild(self):
        counts = self.data.counts
        n_days = counts.shape[1]
        days = range(HISTORY_DAYS, n_days + 1)   # n_days = the day after the last complete day (real forecast)
        rows, feats = [], []
        for i in days:
            day = self.data.date_of(i)
            per_area = [build_features(counts[a, i - HISTORY_DAYS:i], day) for a in range(N_AREAS)]
            feats.append(per_area)
            rows += [to_vector(f, self.model.features) for f in per_area]
        preds = self.model.predict(np.array(rows)).reshape(len(days), N_AREAS).T
        self.pred = np.full((N_AREAS, n_days + 1), np.nan)
        self.pred[:, HISTORY_DAYS:] = preds
        self.feats = feats
        self.proj = self._roll(MAX_AHEAD)
        self._version = self.data.version

    def ensure(self):
        with self.lock:
            if self._version != self.data.version:
                if self.find_saved and self.restore(self.find_saved()):
                    return
                self._rebuild()
                if self.on_rebuild:
                    self.on_rebuild(self)

    # ---- online: the computed result is saved, so that a new server answers at once instead of computing for ten seconds
    def snapshot(self) -> bytes:
        features = np.array([[to_vector(f, self.model.features) for f in day] for day in [*self.feats, *(p["features"] for p in self.proj)]])
        about = {"start": self.data.start.isoformat(), "end": self.data.end.isoformat(), "fetched_at": self.data.fetched_at, "features": list(self.model.features)}
        buffer = io.BytesIO()
        np.savez_compressed(buffer, about=np.array(json.dumps(about)), pred=self.pred, features=features, proj=np.array([p["pred"] for p in self.proj]))
        return buffer.getvalue()

    def restore(self, saved: bytes | None) -> bool:
        """False when there is no saved result, or when it was made from other data."""
        if not saved:
            return False
        with np.load(io.BytesIO(saved), allow_pickle=False) as z:
            about = json.loads(str(z["about"]))
            if (about["end"], about["fetched_at"], about["features"]) != (self.data.end.isoformat(), self.data.fetched_at, list(self.model.features)):
                return False
            pred, vectors, proj = z["pred"], z["features"], z["proj"]
        feats = [[dict(zip(about["features"], map(float, v))) for v in day] for day in vectors]
        past = len(feats) - len(proj)
        self.pred, self.feats = pred, feats[:past]
        self.proj = [{"date": self.forecast_day + dt.timedelta(days=i), "pred": proj[i], "step": i + 1, "features": feats[past + i]} for i in range(len(proj))]
        self._version = self.data.version
        return True

    def use_model(self, model: SparkForest) -> None:
        """Switch to another trained model; everything is computed again on the next request."""
        with self.lock:
            self.model = model
            self._version = -1

    # ---- usual level: real reported crimes, no model
    def usual(self, day: dt.date) -> np.ndarray:
        """Average of the 28 known days before the day (for future days: the latest 28 known days)."""
        counts = self.data.counts[:, :, 0]
        i = min(self.data.day_index(day), counts.shape[1])
        return counts[:, i - USUAL_DAYS:i].mean(axis=1)

    # ---- range helpers
    @property
    def first_day(self) -> dt.date:
        return self.data.date_of(HISTORY_DAYS)

    @property
    def forecast_day(self) -> dt.date:
        return self.data.end + dt.timedelta(days=1)

    @property
    def last_day(self) -> dt.date:
        return self.data.end + dt.timedelta(days=MAX_AHEAD)

    def steps_ahead(self, day: dt.date) -> int:
        """1 = true next-day forecast; 0 = a past day (backtest)."""
        return max(0, (day - self.data.end).days)

    def features_for(self, day: dt.date) -> list[dict]:
        step = self.steps_ahead(day)
        if step >= 1:
            return self.proj[step - 1]["features"]
        return self.feats[self.data.day_index(day) - HISTORY_DAYS]

    def day_table(self, day: dt.date) -> dict:
        """Prediction, baseline and (for past days) the actual count of all 77 areas on one day."""
        self.ensure()
        if not self.first_day <= day <= self.last_day:
            raise ValueError(f"date must be between {self.first_day} and {self.last_day}")
        step = self.steps_ahead(day)
        if step >= 1:
            p = self.proj[step - 1]
            return {"pred": p["pred"], "baseline": np.array([f["lag_7"] for f in p["features"]]), "actual": None,
                    "features": p["features"], "step": step}
        i = self.data.day_index(day)
        pred = self.pred[:, i]
        feats = self.features_for(day)
        actual = self.data.counts[:, i, 0] if i < self.data.counts.shape[1] else None
        return {"pred": pred, "baseline": np.array([f["lag_7"] for f in feats]), "actual": actual, "features": feats, "step": 0}

    def rolling(self, n_days: int) -> list[dict]:
        self.ensure()
        return self.proj[:n_days]

    def _roll(self, n_days: int) -> list[dict]:
        """Forecast n_days ahead: each predicted day is added to the history for the next one.
        Type counts of a predicted day follow the area's type shares of the last 30 days."""
        counts = self.data.counts.copy()
        out = []
        day = self.forecast_day
        for step in range(n_days):
            feats = [build_features(counts[a, -HISTORY_DAYS:], day) for a in range(N_AREAS)]
            pred = self.model.predict(np.array([to_vector(f, self.model.features) for f in feats]))
            out.append({"date": day, "pred": pred, "step": step + 1, "features": feats})
            shares = np.array([[f[s] for s in SHARE_FEATURES] for f in feats])
            new = np.concatenate([pred[:, None], pred[:, None] * shares], axis=1)
            counts = np.concatenate([counts, new[:, None, :]], axis=1)
            day += dt.timedelta(days=1)
        return out

    def area_history(self, area: int, days: int) -> dict:
        self.ensure()
        a = area - 1
        n = self.data.counts.shape[1]
        start = max(HISTORY_DAYS, n - days)
        idx = range(start, n)
        return {
            "dates": [self.data.date_of(i).isoformat() for i in idx],
            "actual": [float(self.data.counts[a, i, 0]) for i in idx],
            "predicted": [round(float(self.pred[a, i]), 3) for i in idx],
            "baseline": [float(self.data.counts[a, i - 7, 0]) for i in idx],
            "forecast": {"date": self.forecast_day.isoformat(), "predicted": round(float(self.pred[a, n]), 3)},
        }

    def backtest(self) -> dict:
        """MAE / RMSE / top-10 hit rate of the model and the baseline over all past days with history."""
        self.ensure()
        counts = self.data.counts
        n = counts.shape[1]
        actual = counts[:, HISTORY_DAYS:n, 0]
        pred = self.pred[:, HISTORY_DAYS:n]
        base = counts[:, HISTORY_DAYS - 7:n - 7, 0]

        def hit(p):
            hits = []
            for d in range(actual.shape[1]):
                top_a = set(np.lexsort((np.arange(N_AREAS), -actual[:, d]))[:10])
                top_p = set(np.lexsort((np.arange(N_AREAS), -p[:, d]))[:10])
                hits.append(len(top_a & top_p) / 10)
            return float(np.mean(hits))

        res = {"days": int(actual.shape[1]), "from": self.first_day.isoformat(), "to": self.data.end.isoformat()}
        for name, p in (("model", pred), ("baseline", base)):
            err = p - actual
            res[name] = {"mae": float(np.abs(err).mean()), "rmse": float(np.sqrt((err ** 2).mean())), "top10_hit_rate": hit(p)}
        res["improvement_pct"] = 100 * (res["baseline"]["mae"] - res["model"]["mae"]) / res["baseline"]["mae"]
        return res
