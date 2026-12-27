"""Background worker: daily accuracy check, and retraining after approval. Runs beside the app.

Run:  app/backend/.venv/bin/python pipeline/worker.py
"""
import datetime as dt
import os
import time
import traceback

from common import BACKEND
from evaluate import BASE_MODEL, evaluate
from logs import app_log
from store import Store, now

CACHE = os.path.join(BACKEND, "cache", "history.json")


def log(message):
    print(f"[{now()}] {message}", flush=True)


def step(store: Store, done):
    """One round. done = what was last checked; a check runs when the day, the data or the live model changes."""
    store.put("worker_seen", now())
    state = (dt.date.today().isoformat(), os.path.getmtime(CACHE) if os.path.exists(CACHE) else None, store.get("active_model", BASE_MODEL),
             (store.one("SELECT max(made_at) AS m FROM predictions") or {})["m"])
    if state[1] and state != done:
        health = evaluate(store)
        app_log("accuracy_check", "warning" if health["alert"] else "info", model_version=health["model_version"], latest_data=health["to"])
        log(f"check: MAE {health['mae']:.3f}, 28-day average {health['mae_mean28']:.3f}, alert {health['alert']} {health['reasons']}")
        done = state
    train_approved(store)
    return done


def train_approved(store: Store):
    """Trains when an administrator has approved a request. Also used by the online job (online.py)."""
    job = store.one("SELECT * FROM jobs WHERE status = 'approved' ORDER BY id LIMIT 1")
    if job and store.move_job(job["id"], ("approved",), "training"):
        app_log("retraining", action="training", job=job["id"])
        try:
            from train import train
            version = train(store, log)
            store.move_job(job["id"], ("training",), "trained", model_version=version)
            app_log("retraining", action="trained", job=job["id"], model_version=version)
        except Exception as e:
            log(traceback.format_exc())
            store.move_job(job["id"], ("training",), "failed", error=str(e)[:300])
            app_log("retraining", "error", action="failed", job=job["id"], error=str(e)[:300])


def fail_interrupted(store: Store):
    """A job that was training when the worker stopped cannot continue."""
    store.run("UPDATE jobs SET status = 'failed', error = 'The worker was stopped during training', updated_at = ? WHERE status = 'training'", (now(),))


def main():
    store, done = Store(), None
    fail_interrupted(store)
    log("worker started")
    while True:
        try:
            done = step(store, done)
        except Exception as e:           # for example Elasticsearch is stopped: try again later
            log(f"will retry: {type(e).__name__}: {str(e)[:200]}")
            time.sleep(45)
        time.sleep(15)


if __name__ == "__main__":
    main()
