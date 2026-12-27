"""Turns predictions and scores into Elasticsearch documents (used by the first load and by the daily check)."""
import datetime as dt

import numpy as np

from common import horizon, scores, top

RULES = {"model": "Model", "lastweek": "Same day last week", "mean28": "28-day average"}


def prediction_docs(kind, version, pred, day, origin, counts, start, names, made_at=None):
    """77 documents for one target day. origin = last day of data the forecast could use.
    kind: next_day (one day ahead, every day), simulated (replayed from a past data date), saved (made by the app beforehand)."""
    o, t = (origin - start).days + 1, (day - start).days          # o = index of the first day after the data
    ahead = t - o + 1
    known = counts[:, :, 0]
    actual = known[:, t] if t < known.shape[1] else None
    # Both simple rules use only days up to the data date, like the model
    lastweek, mean28 = known[:, o - 7 + (ahead - 1) % 7], known[:, o - 28:o].mean(axis=1)
    hot = top(pred)
    actual_hot = top(actual) if actual is not None else None
    for a in range(len(pred)):
        d = {"date": day.isoformat(), "origin": origin.isoformat(), "days_ahead": ahead, "horizon": horizon(ahead), "area": a + 1,
             "area_name": names[a + 1], "model_version": version, "kind": kind, "predicted": round(float(pred[a]), 4),
             "lastweek": float(lastweek[a]), "mean28": round(float(mean28[a]), 4), "hotspot": bool(hot[a])}
        if made_at:
            d["made_at"] = made_at
        if actual is not None:
            y = float(actual[a])
            d.update(actual=y, error=round(d["predicted"] - y, 4), abs_error=round(abs(d["predicted"] - y), 4),
                     abs_error_lastweek=abs(d["lastweek"] - y), abs_error_mean28=round(abs(d["mean28"] - y), 4), actual_hotspot=bool(actual_hot[a]))
            if hot[a]:
                d["hotspot_hit"] = float(actual_hot[a])      # its average = top-10 hit rate
        doc_id = f"next_day|{day}|{a + 1}" if kind == "next_day" else f"{kind}|{version}|{origin}|{day}|{a + 1}"
        yield doc_id, d


def rule_predictions(counts, idx):
    """The two simple rules, one day ahead, for the day indexes idx."""
    c = counts[:, :, 0]
    return {"lastweek": c[:, idx - 7], "mean28": np.stack([c[:, i - 28:i].mean(axis=1) for i in idx], axis=1)}


def metric_docs(pred, counts, start, first, version, limit, data_age=None):
    """Daily error and the average of the last 28 days, for the model and both rules. pred: (77, days), NaN where missing."""
    n = counts.shape[1]
    idx = np.arange((first - start).days, n)
    lines = {"model": pred[:, idx], **rule_predictions(counts, idx)}
    actual = counts[:, idx, 0]
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for rule, p in lines.items():
        for j, i in enumerate(idx):
            day = start + dt.timedelta(days=int(i))
            s = scores(p[:, j:j + 1], actual[:, j:j + 1])
            d = {"date": day.isoformat(), "rule": RULES[rule], "model_version": version, "mae": round(s["mae"], 4), "rmse": round(s["rmse"], 4),
                 "top10_hit_rate": s["top10_hit_rate"], "limit": limit, "checked_at": now}
            if j >= 27:
                d["mae_28d"] = round(float(np.abs(p[:, j - 27:j + 1] - actual[:, j - 27:j + 1]).mean()), 4)
            if data_age is not None and i == n - 1:
                d["data_age_days"] = data_age
            yield f"{day}|{rule}", d
