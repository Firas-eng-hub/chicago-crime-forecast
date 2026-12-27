"""The online worker: one round, started every hour by GitHub Actions (.github/workflows/online.yml).

New crime data -> forecast -> accuracy check, then training if an administrator approved it. It writes to the online database
(DATABASE_URL); the website reads from there. It never switches the model: that is a second decision on the admin page.

Run:     DATABASE_URL=... python pipeline/online.py
Set up:  DATABASE_URL=... ADMIN_PASSWORD=... python pipeline/online.py setup       (tables, first model, administrator)
"""
import json
import os
import sys

from common import ROOT
import hours
from auth import add_user, hash_password
from evaluate import evaluate
from logs import app_log
from models import BASE_MODEL, load
from online_data import OnlineData, snapshot_name
from service import Forecaster
from store import now, open_store
from worker import fail_interrupted, log, train_approved


def setup(store):
    store.create()
    with open(os.path.join(ROOT, "app", "model", "model_info.json")) as f:
        store.run("INSERT INTO models VALUES (?, 'model', ?, ?, NULL) ON CONFLICT DO NOTHING", (BASE_MODEL, "2026-12-03T09:49:00", json.dumps(json.load(f))))
    password = os.environ["ADMIN_PASSWORD"]
    if len(password) < 16:
        sys.exit("ADMIN_PASSWORD needs at least 16 characters: this page is on the internet.")
    if store.one("SELECT 1 AS x FROM users WHERE username = 'admin'"):
        store.run("UPDATE users SET password = ? WHERE username = 'admin'", (hash_password(password),))
    else:
        add_user(store, "admin", password, "Our team", "admin")
    log("tables, first model and administrator are ready")


def update(store, data):
    """Saves the forecast before the data, so that the website never sees new data without its forecast."""
    old = data.fetched_at
    data.refresh()
    if data.error:
        log(data.error)
        app_log("refresh", "error", ok=False, error=data.error)
    version = store.get("active_model", BASE_MODEL)
    fc = Forecaster(load(store, version), data, find_saved=lambda: store.get_file(snapshot_name(version)))
    fc.ensure()
    saved = store.save_forecast(version, data.end, fc.proj)
    if data.fetched_at != old:
        store.put_file(snapshot_name(version), fc.snapshot())
        data.publish()
    if hours.refresh(store, data.end):
        log("busy hours updated")
    log(f"data until {data.end}, model {version}, {saved} new forecasts saved")


def prepare_switch(store, data):
    """Computes the forecast of the other recent models too, so that switching on the admin page is instant."""
    for row in store.all("SELECT version FROM models ORDER BY created_at DESC LIMIT 3"):
        version = row["version"]
        fc = Forecaster(load(store, version), data, on_rebuild=lambda f, v=version: store.put_file(snapshot_name(v), f.snapshot()),
                        find_saved=lambda v=version: store.get_file(snapshot_name(v)))
        fc.ensure()
        log(f"forecast ready for {version}")


def main(argv):
    store = open_store()
    if not store.online:
        sys.exit("DATABASE_URL is missing.")
    if argv == ["setup"]:
        setup(store)
    fail_interrupted(store)              # only one round runs at a time (see the workflow)
    store.put("worker_seen", now())
    data = OnlineData(store)
    update(store, data)
    health = evaluate(store, data)
    log(f"check: MAE {health['mae']:.3f}, 28-day average {health['mae_mean28']:.3f}, alert {health['alert']} {health['reasons']}")
    train_approved(store)
    prepare_switch(store, data)


if __name__ == "__main__":
    main(sys.argv[1:])
