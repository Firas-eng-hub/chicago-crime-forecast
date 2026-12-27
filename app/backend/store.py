"""Database of the app: accounts, sessions, saved forecasts, models and retraining jobs.

On one machine: a small SQLite file. Online (DATABASE_URL is set): Postgres, because the server keeps no files.
The SQL is written for both; PgStore translates the few differences.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
from contextlib import contextmanager

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  account_id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
  org TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('customer', 'admin')), synthetic INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE, session TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS predictions (
  model_version TEXT NOT NULL, origin TEXT NOT NULL, target TEXT NOT NULL, area INTEGER NOT NULL,
  days_ahead INTEGER NOT NULL, predicted REAL NOT NULL, made_at TEXT NOT NULL,
  PRIMARY KEY (model_version, origin, target, area)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS predictions_target ON predictions (target);
CREATE TABLE IF NOT EXISTS models (
  version TEXT PRIMARY KEY, path TEXT NOT NULL, created_at TEXT NOT NULL, info TEXT NOT NULL, comparison TEXT);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL, reason TEXT NOT NULL, source TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, decided_by TEXT, model_version TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (name TEXT PRIMARY KEY, data BLOB NOT NULL, updated_at TEXT NOT NULL);
"""
# waiting -> approved -> training -> trained -> activated ; or rejected / failed
OPEN_STATES = ("waiting", "approved", "training", "trained")


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class Store:
    online = False
    LOCK_JOBS = "BEGIN IMMEDIATE"

    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(DATA_DIR, "app.db")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
        os.chmod(self.path, 0o600)

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            with c:
                yield c
        finally:
            c.close()

    def all(self, sql: str, args=()) -> list[dict]:
        with self.db() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.all(sql, args)
        return rows[0] if rows else None

    def run(self, sql: str, args=()) -> int:
        with self.db() as c:
            return c.execute(sql, args).rowcount

    # ---- small settings
    def get(self, key: str, default=None):
        row = self.one("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def put(self, key: str, value) -> None:
        self.run("INSERT INTO kv VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                 (key, json.dumps(value), now()))

    # ---- files (online only: the crime counts and the retrained models)
    def put_file(self, name: str, data: bytes) -> None:
        self.run("INSERT INTO files VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at", (name, data, now()))

    def get_file(self, name: str) -> bytes | None:
        row = self.one("SELECT data FROM files WHERE name = ?", (name,))
        return bytes(row["data"]) if row else None

    # ---- saved forecasts
    def save_forecast(self, model_version: str, origin: dt.date, steps: list[dict]) -> int:
        """Keeps the first forecast made from each data date, so a later run can never rewrite history."""
        made = now()
        rows = [(model_version, origin.isoformat(), s["date"].isoformat(), a + 1, s["step"], round(float(p), 4), made)
                for s in steps for a, p in enumerate(s["pred"])]
        with self.db() as c:
            return c.executemany("INSERT INTO predictions VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", rows).rowcount

    # ---- retraining jobs
    def open_job(self) -> dict | None:
        marks = ",".join("?" * len(OPEN_STATES))
        return self.one(f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY id DESC LIMIT 1", OPEN_STATES)

    def request_job(self, reason: str, source: str) -> dict | None:
        """One open job at a time; returns None when there is already one."""
        with self.db() as c:
            c.execute(self.LOCK_JOBS)
            marks = ",".join("?" * len(OPEN_STATES))
            if c.execute(f"SELECT 1 FROM jobs WHERE status IN ({marks})", OPEN_STATES).fetchone():
                return None
            t = now()
            return dict(c.execute("INSERT INTO jobs (status, reason, source, created_at, updated_at) VALUES ('waiting', ?, ?, ?, ?) RETURNING *",
                                  (reason, source, t, t)).fetchone())

    def move_job(self, job_id: int, from_states: tuple, to: str, **fields) -> bool:
        """Changes the status only if the job is still in one of from_states."""
        sets = "".join(f", {k} = ?" for k in fields)
        marks = ",".join("?" * len(from_states))
        return self.run(f"UPDATE jobs SET status = ?, updated_at = ?{sets} WHERE id = ? AND status IN ({marks})",
                        (to, now(), *fields.values(), job_id, *from_states)) == 1


class _PgConnection:
    """Looks like a sqlite3 connection for the few calls used here."""
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, args=()):
        return self.connection.execute(sql.replace("?", "%s"), args or None)

    def executemany(self, sql, rows):
        cursor = self.connection.cursor()
        cursor.executemany(sql.replace("?", "%s"), rows)
        return cursor


class PgStore(Store):
    online = True
    LOCK_JOBS = "LOCK TABLE jobs IN EXCLUSIVE MODE"
    SCHEMA = (SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
              .replace(" WITHOUT ROWID", "").replace("REAL", "DOUBLE PRECISION").replace("BLOB", "BYTEA"))

    def __init__(self, url: str):
        self.url = url

    def create(self):
        with self.db() as c:
            c.execute(self.SCHEMA)

    @contextmanager
    def db(self):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(self.url, row_factory=dict_row, prepare_threshold=None, connect_timeout=15) as c:
            yield _PgConnection(c)

    def all(self, sql: str, args=()) -> list[dict]:
        with self.db() as c:
            return c.execute(sql, args).fetchall()


def open_store() -> Store:
    url = os.environ.get("DATABASE_URL")
    return PgStore(url) if url else Store()
