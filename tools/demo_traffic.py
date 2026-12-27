"""Simulated customers for a live demo. Uses the bot accounts, so every event is stored with synthetic = true.

Run:  app/backend/.venv/bin/python tools/demo_traffic.py [minutes]        (default 5; the app must be running)
"""
import datetime as dt
import json
import os
import random
import sys
import threading
import time

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.environ.get("APP_URL", "http://127.0.0.1:8765")
# What each bot looks at most (community areas), and how often it acts (seconds)
BOTS = {"bot-police-1": ([25, 23, 29, 67, 68], 3), "bot-police-2": ([25, 43, 69, 71], 5), "bot-city-1": ([8, 32, 28, 24], 6), "bot-transit-1": ([32, 28, 40], 9)}
FEATURES = dict(lag_1=10, lag_7=10, sum_7=70, sum_30=300, sum_90=900, trend_7_30=1.0, share_theft=.25, share_battery=.18, share_criminal_damage=.1,
                share_narcotics=.03, share_assault=.09, share_domestic=.18)


def bot(username, password, areas, pause, until):
    rnd = random.Random(username)
    with httpx.Client(base_url=APP, timeout=30) as c:
        c.post("/api/login", json={"username": username, "password": password}).raise_for_status()
        send = lambda event, **x: c.post("/api/events", json={"event": event, **x})
        send("page_opened")
        while time.time() < until:
            action = rnd.choices(["area", "date", "view", "range", "whatif", "bad"], [40, 28, 10, 12, 7, 3])[0]
            if action == "area":
                a = rnd.choice(areas) if rnd.random() < .8 else rnd.randint(1, 77)
                send("area_opened", area=a)
                c.get(f"/api/areas/{a}/history", params={"days": 90})
            elif action == "date":
                day = (dt.date.today() + dt.timedelta(days=rnd.choice([0, 1, 1, 2, 3, 5, 7, 14, 25, -15, -30]))).isoformat()
                send("date_chosen", date=day)
                c.get("/api/forecast", params={"date": day})
            elif action == "view":
                send("view_changed", value=rnd.choice(["actual", "error", "predicted"]))
            elif action == "range":
                r = rnd.choice(["week", "month", "month"])
                send("range_changed", value=r)
                c.get("/api/forecast/multi", params={"days": 31 if r == "month" else 8})
            elif action == "whatif":
                send("whatif_used")
                c.post("/api/predict", json={"features": FEATURES, "date": dt.date.today().isoformat()})
            else:
                c.get("/api/forecast", params={"date": "2031-01-01"})        # a refused request, for the error table
            time.sleep(pause * rnd.uniform(.4, 1.6))
        c.post("/api/logout")


def main():
    minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 5
    with open(os.path.join(ROOT, "app", "backend", "data", "demo_accounts.json")) as f:
        passwords = json.load(f)
    until = time.time() + 60 * minutes
    threads = [threading.Thread(target=bot, args=(u, passwords[u], areas, pause, until)) for u, (areas, pause) in BOTS.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print("done")


if __name__ == "__main__":
    main()
