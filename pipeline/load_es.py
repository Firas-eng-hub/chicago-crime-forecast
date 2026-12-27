"""First load of Elasticsearch: areas, 3.3 M clean crimes, error per year, and the 2026 predictions.

Run:  app/backend/.venv/bin/python pipeline/load_es.py [areas] [errors] [predictions] [crimes]     (default: all)
Loading again replaces the same documents, so there are no duplicates.
"""
import csv
import datetime as dt
import json
import os
import sys
import time

import numpy as np
import pyarrow.compute as pc

from common import (BACKEND, DATA, FEATURES, HISTORY_DAYS, SHARE_FEATURES, Elastic, area_names, clean_portal, daily_counts, feature_table,
                    kaggle_table, predict_days, scores)
from data_source import last_complete_day
from features import build_features, to_vector
from forest import SparkForest
from records import metric_docs, prediction_docs, rule_predictions

MODEL, VERSION = os.path.join(BACKEND, "..", "model"), "rf-2021-2025"
FIRST, MAX_AHEAD, MAE_LIMIT = dt.date(2026, 1, 1), 45, 2.65
WEEKDAYS = ["1 Mon", "2 Tue", "3 Wed", "4 Thu", "5 Fri", "6 Sat", "7 Sun"]      # the number keeps them in order in Kibana


def areas(es):
    with open(os.path.join(BACKEND, "cache", "areas.geojson")) as f:
        geo = json.load(f)
    return es.bulk("cc-areas", ((str(x["properties"]["area"]), {"area_key": str(x["properties"]["area"]), "area": x["properties"]["area"],
                   "area_name": x["properties"]["name"], "boundary": x["geometry"]}) for x in geo["features"]), size=10)


def errors(es):
    def docs():
        for run, path in (("Week 2, scikit-learn", "kaggle_w2/error_per_year.csv"), ("Week 3, Spark", "kaggle_w3/spark_error_per_year.csv")):
            with open(os.path.join(DATA, path)) as f:
                for r in csv.DictReader(f):
                    d = {"test_year": r["test_year"], "model": r["model"], "run": run, "mae": float(r["mae"]), "rmse": float(r["rmse"]), "hit_rate": float(r["hit_rate"])}
                    if r["train_mae"]:
                        d["train_mae"] = float(r["train_mae"])
                    yield f"{run}|{r['test_year']}|{r['model']}", d
    return es.bulk("cc-error-per-year", docs())


def crimes(es):
    names, total = area_names(), 0
    portal, log = clean_portal()
    print("portal cleaning:", log, flush=True)
    for source, t in (("Kaggle file (week 2 cleaning)", kaggle_table()), ("Chicago portal", portal)):
        def docs():
            for batch in t.to_batches(max_chunksize=50_000):
                for r in batch.to_pylist():
                    d, wd = r["date"], r["date"].weekday()
                    doc = {"date": d.isoformat(), "hour": d.hour, "weekday": WEEKDAYS[wd], "weekday_no": wd + 1, "year": d.year, "area": r["community_area"],
                           "area_name": names[r["community_area"]], "primary_type": r["primary_type"], "location_description": r["location_description"],
                           "arrest": r["arrest"], "domestic": r["domestic"], "source": source}
                    if r["latitude"] is not None and r["longitude"] is not None:
                        doc["location"] = {"lat": round(r["latitude"], 5), "lon": round(r["longitude"], 5)}
                    yield r["case_number"], doc
        t0 = time.time()
        n = es.bulk("cc-crimes", docs())
        total += n
        print(f"{source}: {n:,} crimes in {time.time() - t0:.0f} s", flush=True)
    return total


def predictions(es):
    names, model = area_names(), SparkForest(MODEL)
    start, today = FIRST - dt.timedelta(days=HISTORY_DAYS + 5), dt.date.today()
    counts = daily_counts(start, today)
    end = last_complete_day(counts, start)
    counts = counts[:, :(end - start).days + 1]
    pred = predict_days(model, feature_table(counts, start)[:, HISTORY_DAYS:])
    pred = np.concatenate([np.full((77, HISTORY_DAYS), np.nan), pred], axis=1)

    # Check against the numbers of progress.md before writing anything
    a, b = (FIRST - start).days, (dt.date(2026, 8, 31) - start).days + 1
    idx = np.arange(a, b)
    print("check January-August 2026 (progress.md: MAE 2.4141 / baseline 3.2885):", scores(pred[:, idx], counts[:, idx, 0]),
          {k: scores(v, counts[:, idx, 0])["mae"] for k, v in rule_predictions(counts, idx).items()}, flush=True)

    def next_day():
        for i in range(a, counts.shape[1]):
            day = start + dt.timedelta(days=i)
            yield from prediction_docs("next_day", VERSION, pred[:, i], day, day - dt.timedelta(days=1), counts, start, names)

    def simulated():
        """Every Monday of 2026: forecast 45 days with only the data known on that day, as the app does."""
        for o in range(a, counts.shape[1] - 1):
            origin = start + dt.timedelta(days=o - 1)
            if origin.weekday() != 0:
                continue
            hist = counts[:, o - HISTORY_DAYS:o].copy()
            for step in range(min(MAX_AHEAD, counts.shape[1] - o)):
                day = origin + dt.timedelta(days=step + 1)
                feats = [build_features(hist[x, -HISTORY_DAYS:], day) for x in range(77)]
                p = model.predict(np.array([to_vector(f, FEATURES) for f in feats]))
                yield from prediction_docs("simulated", VERSION, p, day, origin, counts, start, names)
                shares = np.array([[f[s] for s in SHARE_FEATURES] for f in feats])
                hist = np.concatenate([hist, np.concatenate([p[:, None], p[:, None] * shares], axis=1)[:, None]], axis=1)

    n = es.bulk("cc-predictions", next_day())
    print(f"next-day predictions: {n:,} until {end}", flush=True)
    m = es.bulk("cc-predictions", simulated())
    print(f"simulated 45-day forecasts: {m:,}", flush=True)
    es.bulk("cc-model-metrics", metric_docs(pred, counts, start, FIRST, VERSION, MAE_LIMIT))
    return n + m


def main():
    es, wanted = Elastic(), sys.argv[1:] or ["areas", "errors", "predictions", "crimes"]
    for name in wanted:
        t = time.time()
        n = {"areas": areas, "errors": errors, "crimes": crimes, "predictions": predictions}[name](es)
        print(f"== {name}: {n:,} documents in {time.time() - t:.0f} s", flush=True)
    for index in ("cc-areas", "cc-error-per-year", "cc-predictions", "cc-model-metrics", "cc-crimes"):
        print(index, f"{es.count(index):,}")
    print("crimes until 2026-08-31 (progress.md: 3,260,027):", f"{es.count('cc-crimes', {'range': {'date': {'lt': '2026-09-01'}}}):,}")


if __name__ == "__main__":
    main()
