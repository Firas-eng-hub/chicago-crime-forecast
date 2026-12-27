"""Daily crime counts per community area from the City of Chicago open data portal.

Dataset ijzp-q8t2 ("Crimes - 2001 to Present") is the same data as the BigQuery table used in the notebooks.
An aggregate SoQL query returns counts per (area, day, primary_type, domestic); they are turned into the
same daily table as notebook cell 43: one row per area per day, zero days included.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time

import httpx
import numpy as np

from features import COUNT_COLUMNS, TYPE_LIST

log = logging.getLogger("data_source")

CRIMES_URL = "https://data.cityofchicago.org/resource/ijzp-q8t2.json"
N_AREAS = 77
FETCH_DAYS = 200            # 90 days of history + about 110 days of backtest
PAGE = 50_000
REFRESH_SECONDS = 6 * 3600
TYPE_INDEX = {t: i + 1 for i, t in enumerate(TYPE_LIST)}   # column in COUNT_COLUMNS


def fetch_rows(start: dt.date, client: httpx.Client | None = None) -> list[dict]:
    own = client is None
    client = client or httpx.Client(timeout=120)
    rows, offset = [], 0
    try:
        while True:
            params = {
                "$select": "community_area, date_trunc_ymd(date) AS day, primary_type, domestic, count(*) AS n",
                "$where": f"date >= '{start.isoformat()}T00:00:00' AND community_area IS NOT NULL",
                "$group": "community_area, day, primary_type, domestic",
                "$order": "community_area, day, primary_type, domestic",
                "$limit": PAGE,
                "$offset": offset,
            }
            r = client.get(CRIMES_URL, params=params)
            r.raise_for_status()
            page = r.json()
            rows += page
            if len(page) < PAGE:
                return rows
            offset += PAGE
    finally:
        if own:
            client.close()


def rows_to_counts(rows: list[dict], start: dt.date, end: dt.date) -> np.ndarray:
    """Array (77, n_days, 7) with COUNT_COLUMNS, days start..end inclusive. Cleaning step 7a: area 1-77."""
    n_days = (end - start).days + 1
    counts = np.zeros((N_AREAS, n_days, len(COUNT_COLUMNS)))
    for row in rows:
        try:
            area = int(float(row["community_area"]))
            day = dt.date.fromisoformat(row["day"][:10])
        except (KeyError, ValueError, TypeError):
            continue
        if not 1 <= area <= N_AREAS or not start <= day <= end:
            continue
        n = int(row["n"])
        a, d = area - 1, (day - start).days
        counts[a, d, 0] += n
        col = TYPE_INDEX.get(row.get("primary_type"))
        if col:
            counts[a, d, col] += n
        if row.get("domestic") in (True, "true", "True"):
            counts[a, d, 6] += n
    return counts


def last_complete_day(counts: np.ndarray, start: dt.date) -> dt.date:
    """The portal fills in the last days slowly. Keep days whose city total is at least 60% of the
    median of the 28 days before them, counting back from the end."""
    city = counts[:, :, 0].sum(axis=0)
    i = len(city) - 1
    while i > 28 and city[i] < 0.6 * np.median(city[i - 28:i]):
        i -= 1
    return start + dt.timedelta(days=i)


class CrimeData:
    """Holds the daily table, refreshes it from the portal, keeps a copy on disk."""

    def __init__(self, cache_file: str, fetch=fetch_rows):
        self.cache_file = cache_file
        self.fetch = fetch
        self.lock = threading.Lock()
        self.counts: np.ndarray | None = None
        self.start: dt.date | None = None
        self.end: dt.date | None = None        # last complete day
        self.fetched_at: float = 0.0
        self.error: str | None = None
        self.version = 0
        self._load_cache()

    def _load_cache(self):
        if not os.path.exists(self.cache_file):
            return
        try:
            with open(self.cache_file) as f:
                saved = json.load(f)
            self._set(saved["rows"], dt.date.fromisoformat(saved["start"]), dt.date.fromisoformat(saved["fetched_day"]), saved["fetched_at"])
            log.info("loaded cache from %s (data until %s)", self.cache_file, self.end)
        except Exception as e:   # a broken cache is only a missed shortcut
            log.warning("could not read cache: %s", e)

    def _set(self, rows, start, fetched_day, fetched_at):
        counts = rows_to_counts(rows, start, fetched_day)
        end = last_complete_day(counts, start)
        self.counts = counts[:, : (end - start).days + 1]
        self.start, self.end, self.fetched_at = start, end, fetched_at
        self.version += 1

    def refresh(self, force: bool = False) -> None:
        with self.lock:
            if not force and self.counts is not None and time.time() - self.fetched_at < REFRESH_SECONDS:
                return
            today = dt.date.today()
            start = today - dt.timedelta(days=FETCH_DAYS)
            try:
                rows = self.fetch(start)
            except Exception as e:
                self.error = f"portal unreachable: {e}"
                log.warning(self.error)
                if self.counts is None:
                    raise
                return
            self.error = None
            self._set(rows, start, today, time.time())
            self._save(rows, start, today)

    def _save(self, rows, start, fetched_day):
        os.makedirs(os.path.dirname(self.cache_file), exist_ok=True)
        with open(self.cache_file, "w") as f:
            json.dump({"rows": rows, "start": start.isoformat(), "fetched_day": fetched_day.isoformat(), "fetched_at": self.fetched_at}, f)

    def day_index(self, day: dt.date) -> int:
        return (day - self.start).days

    def date_of(self, i: int) -> dt.date:
        return self.start + dt.timedelta(days=i)
