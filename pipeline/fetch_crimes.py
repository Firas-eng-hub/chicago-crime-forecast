"""Downloads the crime rows needed for Elasticsearch and retraining from the City of Chicago portal.

Same dataset (ijzp-q8t2) as the BigQuery table of the notebooks. Pages with "id > last id" (stable, no offsets).
Output: data/crimes_raw.parquet

Run:  app/backend/.venv/bin/python pipeline/fetch_crimes.py [--since 2020-10-01]
"""
import argparse
import datetime as dt
import io
import json
import os
import time

import httpx
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "https://data.cityofchicago.org/resource/ijzp-q8t2.csv"
COLUMNS = ["id", "case_number", "date", "primary_type", "location_description", "arrest", "domestic",
           "community_area", "latitude", "longitude"]
TYPES = {"id": pa.int64(), "case_number": pa.string(), "date": pa.string(), "primary_type": pa.string(),
         "location_description": pa.string(), "arrest": pa.string(), "domestic": pa.string(),
         "community_area": pa.string(), "latitude": pa.float64(), "longitude": pa.float64()}
PAGE = 50_000


def get(client, params):
    for attempt in range(6):
        try:
            r = client.get(URL, params=params)
            r.raise_for_status()
            return r.content
        except httpx.HTTPError as e:
            print(f"retry {attempt + 1}: {e}", flush=True)
            time.sleep(5 * (attempt + 1))
    raise SystemExit("portal unreachable")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2020-10-01", help="first day; 90 days before the first modelled day")
    since = dt.date.fromisoformat(ap.parse_args().since).isoformat()
    out = os.path.join(ROOT, "data")
    os.makedirs(out, exist_ok=True)
    tables, last, total = [], 0, 0
    with httpx.Client(timeout=180) as client:
        while True:
            body = get(client, {"$select": ",".join(COLUMNS), "$where": f"date >= '{since}T00:00:00' AND id > {last}",
                                "$order": "id", "$limit": PAGE})
            t = pacsv.read_csv(io.BytesIO(body), convert_options=pacsv.ConvertOptions(column_types=TYPES, strings_can_be_null=True))
            if t.num_rows == 0:
                break
            tables.append(t)
            total += t.num_rows
            last = t.column("id")[-1].as_py()
            print(f"{total:,} rows (last id {last})", flush=True)
            if t.num_rows < PAGE:
                break
    tmp = os.path.join(out, "crimes_raw.parquet.tmp")
    pq.write_table(pa.concat_tables(tables), tmp, compression="zstd")
    os.replace(tmp, os.path.join(out, "crimes_raw.parquet"))
    with open(os.path.join(out, "crimes_raw.json"), "w") as f:
        json.dump({"since": since, "rows": total, "fetched_at": dt.datetime.now().isoformat(timespec="seconds")}, f)


if __name__ == "__main__":
    main()
