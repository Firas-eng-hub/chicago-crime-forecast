"""Daily accuracy check: compares forecasts with the real counts, sends the results to Elasticsearch, raises the alert.

Run once:  app/backend/.venv/bin/python pipeline/evaluate.py        (the worker runs it when new data arrives)
"""
import datetime as dt
import os

import numpy as np

from common import BACKEND, HISTORY_DAYS, Elastic, area_names, feature_table, predict_days, scores
from data_source import CrimeData
from records import metric_docs, prediction_docs, rule_predictions
from models import BASE_MODEL, load as load_model
from store import Store

MAE_LIMIT = 2.65        # 10% above the 2.41 of the reference period (January-August 2026)
WINDOW = 28
QUIET_DAYS = 14         # at most one automatic request in this time


def judge(model: dict, mean28: dict) -> list[str]:
    """The two alert rules. Empty list = no alert."""
    reasons = []
    if model["mae"] > MAE_LIMIT:
        reasons.append(f"The 28-day error is {model['mae']:.2f}, above the limit of {MAE_LIMIT}.")
    if model["mae"] > mean28["mae"]:
        reasons.append(f"The simple 28-day average ({mean28['mae']:.3f}) is now better than the model ({model['mae']:.3f}).")
    return reasons


def evaluate(store: Store, data: CrimeData | None = None) -> dict:
    data = data or CrimeData(os.path.join(BACKEND, "cache", "history.json"))
    counts, start, end = data.counts, data.start, data.end
    n = counts.shape[1]
    version = store.get("active_model", BASE_MODEL)
    model = load_model(store, version)
    pred = np.full((77, n), np.nan)
    pred[:, HISTORY_DAYS:] = predict_days(model, feature_table(counts, start)[:, HISTORY_DAYS:])

    idx = np.arange(n - WINDOW, n)
    actual = counts[:, idx, 0]
    m = scores(pred[:, idx], actual)
    rules = {k: scores(v, actual) for k, v in rule_predictions(counts, idx).items()}
    reasons = judge(m, rules["mean28"])
    health = {**m, "mae_mean28": rules["mean28"]["mae"], "mae_lastweek": rules["lastweek"]["mae"], "limit": MAE_LIMIT, "alert": bool(reasons), "reasons": reasons,
              "from": (end - dt.timedelta(days=WINDOW - 1)).isoformat(), "to": end.isoformat(), "model_version": version,
              "checked_at": dt.datetime.now().isoformat(timespec="seconds")}
    store.put("model_health", health)
    if reasons:
        since = (dt.datetime.now() - dt.timedelta(days=QUIET_DAYS)).isoformat(timespec="seconds")
        if not store.one("SELECT 1 FROM jobs WHERE source = 'automatic' AND created_at > ?", (since,)):
            store.request_job(" ".join(reasons), "automatic")

    if not store.online:                # Elasticsearch and Kibana run on the local machine only
        push(store, counts, start, end, pred, version)
    return health


def push(store, counts, start, end, pred, version):
    es, names = Elastic(), area_names()
    # Days already scored with an earlier model keep that model's result
    r = es.call("POST", "/cc-predictions/_search", {"size": 0, "query": {"bool": {"filter": [{"term": {"kind": "next_day"}}],
                "must_not": [{"term": {"model_version": version}}]}}, "aggs": {"last": {"max": {"field": "date"}}}})
    last_other = r["aggregations"]["last"].get("value")
    first = max(start + dt.timedelta(days=HISTORY_DAYS), end - dt.timedelta(days=60))
    if last_other:
        first = max(first, dt.datetime.fromtimestamp(last_other / 1000, dt.timezone.utc).date() + dt.timedelta(days=1))

    def docs():
        for i in range((first - start).days, counts.shape[1]):
            day = start + dt.timedelta(days=i)
            yield from prediction_docs("next_day", version, pred[:, i], day, day - dt.timedelta(days=1), counts, start, names)
        # Forecasts the app really made and saved; the real count is added when it is known (days still changing: last 20)
        rows = store.all("SELECT * FROM predictions WHERE target >= ? AND origin >= ? ORDER BY model_version, origin, target, area",
                         ((end - dt.timedelta(days=20)).isoformat(), (start + dt.timedelta(days=WINDOW)).isoformat()))
        for k in range(0, len(rows), 77):
            g = rows[k:k + 77]
            origin = dt.date.fromisoformat(g[0]["origin"])
            if origin <= end:
                yield from prediction_docs("saved", g[0]["model_version"], np.array([x["predicted"] for x in g]), dt.date.fromisoformat(g[0]["target"]),
                                           origin, counts, start, names, made_at=dt.datetime.fromisoformat(g[0]["made_at"]).astimezone().isoformat())

    n = es.bulk("cc-predictions", docs())
    age = (dt.date.today() - end).days
    scored = [(i, d) for i, d in metric_docs(pred, counts, start, start + dt.timedelta(days=HISTORY_DAYS), version, MAE_LIMIT, age) if d["date"] >= first.isoformat()]
    es.bulk("cc-model-metrics", scored)
    print(f"sent {n:,} predictions and {len(scored)} accuracy records (new data until {end})", flush=True)


if __name__ == "__main__":
    print(evaluate(Store()))
