"""Community area boundaries and names (portal dataset igwz-8jzy), cached to disk."""
from __future__ import annotations

import json
import os

import time

import httpx

GEOJSON_URL = "https://data.cityofchicago.org/resource/igwz-8jzy.geojson"


BUNDLED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "areas.geojson")     # the boundaries never change


def load_areas(cache_file: str) -> dict:
    if not os.path.exists(cache_file) and os.path.exists(BUNDLED):
        cache_file = BUNDLED
    if os.path.exists(cache_file):
        with open(cache_file) as f:
            return json.load(f)
    last = None
    for attempt in range(3):
        try:
            r = httpx.get(GEOJSON_URL, params={"$limit": 100}, timeout=60)
            r.raise_for_status()
            break
        except httpx.HTTPError as e:
            last = e
            time.sleep(2 * (attempt + 1))
    else:
        raise last
    geo = r.json()
    for feature in geo["features"]:
        p = feature["properties"]
        number = p.get("area_numbe") or p.get("area_num_1") or p.get("area_number")
        feature["properties"] = {"area": int(float(number)), "name": (p.get("community") or "").title()}
    geo["features"].sort(key=lambda f: f["properties"]["area"])
    os.makedirs(os.path.dirname(cache_file), exist_ok=True)
    with open(cache_file, "w") as f:
        json.dump(geo, f)
    return geo


def area_names(geo: dict) -> dict[int, str]:
    return {f["properties"]["area"]: f["properties"]["name"] for f in geo["features"]}
