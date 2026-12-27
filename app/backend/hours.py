"""At which hours crimes happen in each area: the last 365 days, by day of the week and hour. Kept in the database (key "hours").

Reports filed at exactly 00:00 are left out: they were more than half of the hour after midnight, because an unknown time is often
recorded as midnight.
"""
import datetime as dt
import logging

import httpx

from data_source import CRIMES_URL, N_AREAS

DAYS = 365
RENEW_DAYS = 7
MIN_CRIMES = 400            # fewer than this on weekdays or at weekends: all days are used together
log = logging.getLogger("hours")


def fetch_hours(first: dt.date, last: dt.date) -> list[dict]:
    r = httpx.get(CRIMES_URL, timeout=120, params={
        "$select": "community_area, date_extract_dow(date) AS dow, date_extract_hh(date) AS hour, count(*) AS n",
        "$where": f"date between '{first}T00:00:00' and '{last}T23:59:59' AND community_area IS NOT NULL "
                  "AND NOT (date_extract_hh(date) = 0 AND date_extract_mm(date) = 0)",
        "$group": "community_area, dow, hour", "$limit": 50_000})
    r.raise_for_status()
    return r.json()


def refresh(store, last: dt.date, fetch=fetch_hours) -> bool:
    """Downloads the hours again when the saved ones are a week old. A failure only means older hours."""
    saved = store.get("hours")
    if saved and (last - dt.date.fromisoformat(saved["to"])).days < RENEW_DAYS:
        return False
    first = last - dt.timedelta(days=DAYS - 1)
    try:
        rows = fetch(first, last)
    except Exception as e:
        log.warning("hours not updated: %s", e)
        return False
    counts = [[[0] * 24 for _ in range(7)] for _ in range(N_AREAS)]          # area, day of the week (0 = Sunday), hour
    for row in rows:
        area = int(float(row["community_area"]))
        if 1 <= area <= N_AREAS:
            counts[area - 1][int(row["dow"])][int(row["hour"])] += int(row["n"])
    store.put("hours", {"from": first.isoformat(), "to": last.isoformat(), "counts": counts})
    return True


def profile(saved: dict, area: int, day: dt.date) -> dict:
    """Share of the day's crimes in each hour, for days like the chosen one, and the four busiest hours in a row."""
    week = saved["counts"][area - 1]
    weekend = day.weekday() >= 5
    groups = {"weekend": (0, 6), "weekday": (1, 2, 3, 4, 5), "all": range(7)}
    kind = "weekend" if weekend else "weekday"
    total = lambda k: [sum(week[d][h] for d in groups[k]) for h in range(24)]
    if sum(total(kind)) < MIN_CRIMES:
        kind = "all"
    hours = total(kind)
    n = sum(hours)
    windows = [sum(hours[(h + i) % 24] for i in range(4)) for h in range(24)]
    start = max(range(24), key=lambda h: windows[h])
    return {"area": area, "days": kind, "from": saved["from"], "to": saved["to"], "crimes": n,
            "share": [round(h / n, 4) if n else 0 for h in hours],
            "busiest": {"from": start, "to": (start + 4) % 24, "share": round(windows[start] / n, 4) if n else 0}}
