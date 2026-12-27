"""One approved retraining: fresh data -> training table -> Spark on Kaggle -> comparison with the live model on unseen days.

It never replaces the live model. That needs a second decision on the admin page.
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from common import DATA, FEATURES, HISTORY_DAYS, ROOT, SPLIT, daily_counts, feature_table, predict_days, scores
from data_source import last_complete_day
import models
from evaluate import BASE_MODEL, load_model
from forest import SparkForest
from records import rule_predictions

HERE = os.path.dirname(os.path.abspath(__file__))
KAGGLE = os.path.join(HERE, ".venv", "bin", "kaggle")
KAGGLE = KAGGLE if os.path.exists(KAGGLE) else "kaggle"
SLUG = os.environ.get("KAGGLE_SLUG", "crime-forecast-retraining")     # the online job has its own, so the two never collide
HOLD_OUT_DAYS = 61          # the last two months: records still being corrected, and the days used to compare the models
TRAIN_YEARS = 5
PARAMS = {"n_estimators": 200, "max_depth": 14, "min_samples_leaf": 10, "max_features": 0.5}


def kaggle(*args, check=True) -> str:
    env = dict(os.environ)
    if "KAGGLE_API_TOKEN" not in env:
        with open(os.path.join(ROOT, ".env")) as f:
            env.update(dict(x.strip().split("=", 1) for x in f if "=" in x and not x.startswith("#")))
    r = subprocess.run([KAGGLE, *args], env=env, capture_output=True, text=True, timeout=900)
    if check and r.returncode:
        raise RuntimeError(f"kaggle {args[0]} {args[1]}: {(r.stderr or r.stdout)[-400:]}")
    return r.stdout + r.stderr


def username() -> str:
    for line in kaggle("config", "view").splitlines():
        if "username:" in line and "None" not in line:
            return line.split("username:")[1].strip()
    first = [x for x in kaggle("kernels", "list", "--mine", "--csv").splitlines() if "/" in x.split(",")[0]]
    return first[0].split("/")[0]


def prepare(folder: str) -> tuple[dict, dt.date, np.ndarray, np.ndarray, dt.date]:
    subprocess.run([sys.executable, os.path.join(HERE, "fetch_crimes.py"), "--since", SPLIT.isoformat()], check=True, timeout=3600)
    today = dt.date.today()
    train_to = today - dt.timedelta(days=HOLD_OUT_DAYS)
    train_from = train_to.replace(year=train_to.year - TRAIN_YEARS, day=min(train_to.day, 28)) + dt.timedelta(days=1)
    start = train_from - dt.timedelta(days=HISTORY_DAYS)
    counts = daily_counts(start, today)
    end = last_complete_day(counts, start)
    counts = counts[:, :(end - start).days + 1]
    X = feature_table(counts, start)
    a, b = (train_from - start).days, (train_to - start).days + 1
    flat = X[:, a:b].reshape(-1, len(FEATURES))
    assert not np.isnan(flat).any()
    table = pa.table({**{f: flat[:, i] for i, f in enumerate(FEATURES)}, "count": counts[:, a:b, 0].reshape(-1)})
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    pq.write_table(table, os.path.join(folder, "train.parquet"), compression="snappy")
    info = {"model": "rf", "params": PARAMS, "features": FEATURES, "target": "count", "train_from": train_from.isoformat(), "train_to": train_to.isoformat(),
            "rows": table.num_rows, "quick_test": False}
    with open(os.path.join(folder, "train_info.json"), "w") as f:
        json.dump(info, f, indent=2)
    return info, start, counts, X, train_to


def run_on_kaggle(folder: str, out: str, log=print):
    user = username()
    with open(os.path.join(folder, "dataset-metadata.json"), "w") as f:
        json.dump({"title": SLUG + "-data", "id": f"{user}/{SLUG}-data", "licenses": [{"name": "other"}]}, f)
    exists = f"{user}/{SLUG}-data" in kaggle("datasets", "list", "--mine", "--csv")
    if exists:
        kaggle("datasets", "version", "-p", folder, "-m", dt.datetime.now().isoformat(timespec="seconds"))
    else:
        kaggle("datasets", "create", "-p", folder)              # private by default
    time.sleep(20)
    for _ in range(60):
        if "ready" in kaggle("datasets", "status", f"{user}/{SLUG}-data", check=False).lower():
            break
        time.sleep(10)
    job = os.path.join(DATA, "kaggle_job")
    shutil.rmtree(job, ignore_errors=True)
    shutil.copytree(os.path.join(HERE, "kaggle_train"), job)
    with open(os.path.join(job, "kernel-metadata.json"), "w") as f:
        json.dump({"id": f"{user}/{SLUG}", "title": SLUG, "code_file": "train_spark.py", "language": "python", "kernel_type": "script", "is_private": True,
                   "enable_gpu": False, "enable_internet": True, "dataset_sources": [f"{user}/{SLUG}-data"], "competition_sources": [], "kernel_sources": []}, f)
    log(kaggle("kernels", "push", "-p", job).strip())
    t = time.time()
    while time.time() - t < 3 * 3600:
        time.sleep(30)
        status = kaggle("kernels", "status", f"{user}/{SLUG}", check=False).lower()
        if "complete" in status:
            break
        if "error" in status or "cancel" in status:
            raise RuntimeError("Kaggle run failed: " + status.strip()[-300:])
    else:
        raise RuntimeError("Kaggle run took more than 3 hours")
    log(f"Kaggle run finished after {time.time() - t:.0f} s")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    kaggle("kernels", "output", f"{user}/{SLUG}", "-p", out)


def verdict_for(gain: float) -> str:
    """Same rule as week 2: differences under 1% do not decide anything."""
    text = f"The new model's error is {abs(gain):.2f}% {'lower' if gain > 0 else 'higher'} than the current one. "
    if abs(gain) < 1:
        return text + "That is less than 1%, so the two are practically equal: there is no need to switch."
    return text + ("Recommendation: use the new model." if gain > 0 else "Recommendation: keep the current model.")


def compare(old_name, old, new_name, new, counts, start, X, first: dt.date) -> dict:
    idx = np.arange((first - start).days, counts.shape[1])
    actual, block = counts[:, idx, 0], X[:, idx]
    rows = [{"name": f"New: {new_name}", **scores(predict_days(new, block), actual)}, {"name": f"In use: {old_name}", **scores(predict_days(old, block), actual)}]
    rules = rule_predictions(counts, idx)
    rows += [{"name": "28-day average", **scores(rules["mean28"], actual)}, {"name": "Same day last week", **scores(rules["lastweek"], actual)}]
    gain = 100 * (rows[1]["mae"] - rows[0]["mae"]) / rows[1]["mae"]
    verdict = verdict_for(gain)
    return {"from": first.isoformat(), "to": (start + dt.timedelta(days=counts.shape[1] - 1)).isoformat(), "days": len(idx), "rows": rows, "gain_pct": gain, "verdict": verdict}


def train(store, log=print) -> str:
    folder, out = os.path.join(DATA, "train"), os.path.join(DATA, "kaggle_out")
    info, start, counts, X, train_to = prepare(folder)
    log(f"training table: {info['rows']:,} rows, {info['train_from']} to {info['train_to']}")
    run_on_kaggle(folder, out, log)

    base = version = f"rf-to-{train_to}"
    k = 2
    while store.one("SELECT 1 FROM models WHERE version = ?", (version,)):
        version, k = f"{base}-{k}", k + 1
    target = os.path.join(ROOT, "app", "models", version)
    shutil.rmtree(target, ignore_errors=True)
    with zipfile.ZipFile(os.path.join(out, "model.zip")) as z:
        z.extractall(target)
    new = SparkForest(target)
    if (new.info["train_to"], new.info["rows"]) != (info["train_to"], info["rows"]):
        raise RuntimeError("Kaggle returned a model trained on other data")
    with open(os.path.join(target, "spark_check.json")) as f:
        spark = json.load(f)
    gap = float(np.abs(new.predict_raw(np.array(spark["X"])) - np.array(spark["prediction"])).max())
    log(f"numpy reader against Spark's own predictions, {len(spark['X'])} rows: largest difference {gap:.2e}")
    if gap > 1e-6:
        raise RuntimeError(f"The app does not read this model like Spark (difference {gap})")
    active = store.get("active_model", BASE_MODEL)
    result = compare(active, load_model(store, active), version, new, counts, start, X, train_to + dt.timedelta(days=1))
    result["spark_check"] = {"rows": len(spark["X"]), "max_difference": gap}
    if store.online:
        log(f"model saved in the database: {models.upload(store, version, new) / 1e6:.1f} MB")
    store.run("INSERT INTO models VALUES (?, ?, ?, ?, ?)",
              (version, f"models/{version}", dt.datetime.now().isoformat(timespec="seconds"), json.dumps(new.info), json.dumps(result)))
    log(json.dumps(result, indent=1))
    return version
