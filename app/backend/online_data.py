"""The crime counts and the forecasts when the app is online: kept in the database, because the server keeps no files.

The scheduled job (pipeline/online.py) downloads and computes them. The website only reads them.
"""
import datetime as dt
import io

import numpy as np

from data_source import CrimeData, fetch_rows

HISTORY = "history"


def snapshot_name(version: str) -> str:
    return "forecast/" + version


class OnlineData(CrimeData):
    def __init__(self, store, fetch=fetch_rows):
        self.store, self.stamp = store, None
        super().__init__("", fetch)

    def _load_cache(self):
        self.reload()

    def reload(self) -> bool:
        """Reads the saved counts again if they changed."""
        row = self.store.one("SELECT updated_at FROM files WHERE name = ?", (HISTORY,))
        if not row or row["updated_at"] == self.stamp:
            return False
        with np.load(io.BytesIO(self.store.get_file(HISTORY)), allow_pickle=False) as z:
            counts, start, fetched_at = z["counts"].astype(float), dt.date.fromisoformat(str(z["start"])), float(z["fetched_at"])
        self.counts, self.start, self.fetched_at = counts, start, fetched_at
        self.end = start + dt.timedelta(days=counts.shape[1] - 1)
        self.version += 1
        self.stamp = row["updated_at"]
        return True

    def _save(self, rows, start, fetched_day):
        """Not saved here: the job first computes the forecast, then calls publish()."""

    def publish(self) -> None:
        buffer = io.BytesIO()
        np.savez_compressed(buffer, counts=self.counts.astype("i4"), start=np.array(self.start.isoformat()), fetched_at=np.array(self.fetched_at))
        self.store.put_file(HISTORY, buffer.getvalue())
        self.stamp = self.store.one("SELECT updated_at FROM files WHERE name = ?", (HISTORY,))["updated_at"]
