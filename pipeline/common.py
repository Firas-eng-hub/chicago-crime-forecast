"""Shared by the pipeline scripts: the clean crime table, the daily counts, the 18 features and the scores."""
import datetime as dt
import json
import os
import sys

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
BACKEND = os.path.join(ROOT, "app", "backend")
sys.path.insert(0, BACKEND)
from features import FEATURES, HISTORY_DAYS, SHARE_FEATURES, TYPE_LIST, time_features   # noqa: E402  (same features as the app)

N_AREAS, TOP_K = 77, 10
KAGGLE_CLEAN = os.path.join(DATA, "kaggle_w2", "crimes_clean.parquet")      # up to 2026-08-31, cleaned in week 2
PORTAL_RAW = os.path.join(DATA, "crimes_raw.parquet")                      # after that, from the portal
OLD_COUNTS = os.path.join(ROOT, "pipeline", "counts_until_2026-08.npz")    # daily counts of the same table, small enough for the repository
SPLIT = dt.date(2026, 9, 1)
TYPE_FIXES = {"NON - CRIMINAL": "NON-CRIMINAL", "NON-CRIMINAL (SUBJECT SPECIFIED)": "NON-CRIMINAL", "CRIM SEXUAL ASSAULT": "CRIMINAL SEXUAL ASSAULT"}
COLUMNS = ["case_number", "date", "community_area", "primary_type", "location_description", "arrest", "domestic", "latitude", "longitude"]


def clean_portal() -> tuple[pa.Table, dict]:
    """The week 2 cleaning steps 6 to 9, on the portal rows from SPLIT on. Returns the table and the rows removed per step."""
    t = pq.read_table(PORTAL_RAW)
    log = {"read": t.num_rows}
    t = t.set_column(t.column_names.index("date"), "date", pc.strptime(pc.utf8_slice_codeunits(t["date"], 0, 19), "%Y-%m-%dT%H:%M:%S", "us"))
    t = t.set_column(t.column_names.index("community_area"), "community_area", pc.cast(pc.cast(t["community_area"], pa.float64()), pa.int64()))
    steps = [("after SPLIT", lambda t: pc.greater_equal(t["date"], pa.scalar(dt.datetime.combine(SPLIT, dt.time())))),
             ("6. empty date or area", lambda t: pc.and_(pc.is_valid(t["date"]), pc.is_valid(t["community_area"]))),
             ("7a. area not in 1-77", lambda t: pc.and_(pc.greater_equal(t["community_area"], 1), pc.less_equal(t["community_area"], N_AREAS))),
             ("7b. outside Chicago", lambda t: pc.or_(pc.or_(pc.is_null(t["latitude"]), pc.is_null(t["longitude"])), pc.fill_null(pc.and_(
                 pc.and_(pc.greater_equal(t["latitude"], 41.60), pc.less_equal(t["latitude"], 42.05)),
                 pc.and_(pc.greater_equal(t["longitude"], -87.95), pc.less_equal(t["longitude"], -87.50))), False)))]
    for name, keep in steps:
        n = t.num_rows
        t = t.filter(keep(t))
        log[name] = n - t.num_rows
    seen, first = set(), []
    for c in t["case_number"].to_pylist():
        first.append(c is None or c not in seen)
        seen.add(c)
    log["8. duplicate case numbers"] = len(first) - sum(first)
    t = t.filter(pa.array(first))
    for col in ("primary_type", "location_description"):
        v = pc.fill_null(pc.utf8_trim_whitespace(pc.replace_substring_regex(pc.utf8_upper(t[col]), r"\s+", " ")), "UNKNOWN")
        if col == "primary_type":
            v = pa.chunked_array([pa.array([TYPE_FIXES.get(x, x) for x in v.to_pylist()])])
        t = t.set_column(t.column_names.index(col), col, v)
    for col in ("arrest", "domestic"):
        t = t.set_column(t.column_names.index(col), col, pc.equal(pc.utf8_lower(t[col]), "true"))
    log["left"] = t.num_rows
    return t.select(COLUMNS), log


def kaggle_table(columns=COLUMNS) -> pa.Table:
    t = pq.read_table(KAGGLE_CLEAN, columns=columns)
    for col in ("primary_type", "location_description"):
        if col in columns:
            t = t.set_column(t.column_names.index(col), col, pc.cast(t[col], pa.string()))
    return t


def add_old_counts(out: np.ndarray, start: dt.date) -> None:
    """Used where the big Kaggle file is missing (the online job). Same numbers as counting its rows."""
    with np.load(OLD_COUNTS) as z:
        old, first = z["counts"], dt.date.fromisoformat(str(z["start"]))
    shift = (start - first).days
    if shift < 0:
        raise ValueError(f"the saved counts begin on {first}")
    part = old[:, shift:shift + out.shape[1]]
    out[:, :part.shape[1]] += part


def daily_counts(start: dt.date, end: dt.date) -> np.ndarray:
    """Array (77 areas, days, 7): count, 5 crime types, domestic. The same table as notebook cell 43."""
    n = (end - start).days + 1
    out = np.zeros((N_AREAS, n, 2 + len(TYPE_LIST)))
    cols = ["date", "community_area", "primary_type", "domestic"]
    tables = [clean_portal()[0].select(cols)]
    if os.path.exists(KAGGLE_CLEAN):
        tables.append(kaggle_table(cols))
    else:
        add_old_counts(out, start)
    for t in tables:
        day = pc.cast(pc.cast(t["date"], pa.date32()), pa.int32()).to_numpy() - (start - dt.date(1970, 1, 1)).days
        area = t["community_area"].to_numpy() - 1
        ok = (day >= 0) & (day < n)
        np.add.at(out[:, :, 0], (area[ok], day[ok]), 1)
        for i, name in enumerate(TYPE_LIST):
            m = ok & pc.equal(t["primary_type"], name).to_numpy(zero_copy_only=False)
            np.add.at(out[:, :, 1 + i], (area[m], day[m]), 1)
        m = ok & t["domestic"].to_numpy(zero_copy_only=False).astype(bool)
        np.add.at(out[:, :, -1], (area[m], day[m]), 1)
    return out


def feature_table(counts: np.ndarray, start: dt.date) -> np.ndarray:
    """Features of every area and day, from earlier days only: array (77, days, 18); NaN during the first 90 days.
    Vectorised version of features.build_features (tests check they are equal)."""
    n_areas, n, _ = counts.shape
    total = np.concatenate([np.zeros((n_areas, 1, counts.shape[2])), np.cumsum(counts, axis=1)], axis=1)
    X = np.full((n_areas, n, len(FEATURES)), np.nan)
    d = np.arange(HISTORY_DAYS, n)
    past = lambda w: total[:, d] - total[:, d - w]
    s7, s30, s90 = past(7)[..., 0], past(30), past(90)[..., 0]
    c30 = s30[..., 0]
    safe = np.where(c30 > 0, c30, 1)
    values = {"lag_1": counts[:, d - 1, 0], "lag_7": counts[:, d - 7, 0], "sum_7": s7, "sum_30": c30, "sum_90": s90,
              "trend_7_30": np.where(c30 > 0, (s7 / 7) / (safe / 30), 1.0)}
    for i, name in enumerate(SHARE_FEATURES):
        values[name] = np.where(c30 > 0, s30[..., i + 1] / safe, 0.0)
    calendar = [time_features(start + dt.timedelta(days=int(i))) for i in d]
    for j, name in enumerate(FEATURES):
        X[:, d, j] = values[name] if name in values else np.array([c[name] for c in calendar], dtype=float)
    return X


def predict_days(model, X: np.ndarray) -> np.ndarray:
    """One-day-ahead predictions for a (77, days, 18) block."""
    flat, out = X.reshape(-1, X.shape[-1]), []
    for i in range(0, len(flat), 4000):
        out.append(model.predict(flat[i:i + 4000]))
    return np.concatenate(out).reshape(X.shape[:2])


def top(values: np.ndarray, k: int = TOP_K) -> np.ndarray:
    """True for the k highest areas; ties go to the lower area number, like the notebook."""
    mask = np.zeros(len(values), dtype=bool)
    mask[np.lexsort((np.arange(len(values)), -values))[:k]] = True
    return mask


def scores(pred: np.ndarray, actual: np.ndarray) -> dict:
    """MAE, RMSE and top-10 hit rate of (77, days) arrays."""
    err = pred - actual
    hits = [(top(pred[:, d]) & top(actual[:, d])).sum() / TOP_K for d in range(actual.shape[1])]
    return {"mae": float(np.abs(err).mean()), "rmse": float(np.sqrt((err ** 2).mean())), "top10_hit_rate": float(np.mean(hits))}


def area_names() -> dict[int, str]:
    with open(os.path.join(BACKEND, "cache", "areas.geojson")) as f:
        return {x["properties"]["area"]: x["properties"]["name"] for x in json.load(f)["features"]}


def horizon(days_ahead: int) -> str:
    for last, label in ((1, "1 day"), (7, "2-7 days"), (14, "8-14 days"), (30, "15-30 days")):
        if days_ahead <= last:
            return label
    return "31-45 days"


# ---------------------------------------------------------------- Elasticsearch

class Elastic:
    def __init__(self):
        with open(os.path.join(ROOT, "infra", ".env")) as f:
            env = dict(x.strip().split("=", 1) for x in f if "=" in x and not x.startswith("#"))
        self.http = httpx.Client(base_url="http://127.0.0.1:9200", auth=("cc_loader", env["LOADER_PASSWORD"]), timeout=120)

    def call(self, method: str, path: str, body=None) -> dict:
        r = self.http.request(method, path, json=body)
        r.raise_for_status()
        return r.json()

    def bulk(self, index: str, docs, size: int = 4000) -> int:
        """docs: (id, document) pairs. The same id replaces the old document, so loading twice creates no duplicates."""
        n, lines = 0, []

        def send():
            r = self.http.post(f"/{index}/_bulk", content="".join(lines), headers={"Content-Type": "application/x-ndjson"},
                               params={"filter_path": "errors,items.*.error"})
            r.raise_for_status()
            if r.json()["errors"]:
                raise RuntimeError(str([i for i in r.json()["items"] if i][:2])[:800])

        for doc_id, doc in docs:
            lines.append(json.dumps({"index": {"_id": doc_id}}) + "\n" + json.dumps(doc) + "\n")
            n += 1
            if len(lines) >= size:
                send()
                lines = []
        if lines:
            send()
        return n

    def count(self, index: str, query: dict | None = None) -> int:
        self.call("POST", f"/{index}/_refresh")
        return self.call("POST", f"/{index}/_count", {"query": query or {"match_all": {}}})["count"]
