"""Structured logs: one JSON object per line, picked up by Filebeat.

logs/app.jsonl     requests, errors, data refreshes, model changes
logs/events.jsonl  what people use in the app (account id only: no names, no emails, no IP addresses)

The app only writes files. If Elasticsearch is down nothing is lost: Filebeat sends the rest later.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

LOG_DIR = os.environ.get("LOG_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"))


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _writer(name: str) -> logging.Logger:
    log = logging.getLogger("jsonl." + name)
    log.setLevel(logging.INFO)
    log.propagate = False
    path = os.path.join(LOG_DIR, name + ".jsonl")
    if not any(getattr(h, "baseFilename", None) == os.path.abspath(path) for h in log.handlers):
        for h in list(log.handlers):
            log.removeHandler(h)
            h.close()
        if os.environ.get("DATABASE_URL"):           # online: no files, the host collects what is printed
            if not log.handlers:
                log.addHandler(logging.StreamHandler(sys.stdout))
            return log
        os.makedirs(LOG_DIR, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=20_000_000, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
    return log


def _write(file: str, record: dict) -> None:
    record = {"@timestamp": now_iso(), **{k: v for k, v in record.items() if v is not None}}
    _writer(file).info(json.dumps(record, ensure_ascii=False, default=str))


def app_log(kind: str, level: str = "info", **fields) -> None:
    """kind: request, error, refresh, model, auth, forecast_saved ..."""
    _write("app", {"kind": kind, "level": level, **fields})


def usage_event(event: str, user: dict, **fields) -> None:
    _write("events", {"event": event, "account_id": user["account_id"], "org": user["org"], "role": user["role"],
                      "session": user.get("session"), "synthetic": bool(user.get("synthetic")), **fields})
