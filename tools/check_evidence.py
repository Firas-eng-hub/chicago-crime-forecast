"""Proof tests on the running stack. Prints what is saved in docs/evidence/.

  python tools/check_evidence.py access     what the read-only customer account can and cannot do
  python tools/check_evidence.py outage     nothing is lost while Elasticsearch is stopped (stops and starts the container)
"""
import json
import os
import subprocess
import sys
import time

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
env = dict(x.strip().split("=", 1) for x in open(os.path.join(ROOT, "infra", ".env")) if "=" in x and x[0] != "#")
ES, APP = "http://127.0.0.1:9200", "http://127.0.0.1:8765"


def access():
    c = httpx.Client(base_url=ES, auth=("customer", env["CUSTOMER_PASSWORD"]), timeout=30)
    for what, method, path, expected in (("read crimes", "GET", "/cc-crimes/_count", 200), ("read predictions", "GET", "/cc-predictions/_count", 200),
                                         ("read usage of other customers", "GET", "/cc-usage/_search", 403), ("read app logs", "GET", "/cc-applog/_search", 403),
                                         ("read model metrics", "GET", "/cc-model-metrics/_search", 403), ("delete a crime", "DELETE", "/cc-crimes/_doc/does-not-exist", 403)):
        s = c.request(method, path).status_code
        print(f"{'ok  ' if s == expected else 'FAIL'} customer: {what:32} -> {s}")
    k = httpx.Client(base_url="http://127.0.0.1:5601", auth=("customer", env["CUSTOMER_PASSWORD"]), headers={"kbn-xsrf": "x"}, timeout=60)
    for what, path, good in (("open the customer dashboard", "/s/customer/api/saved_objects/_find?type=dashboard", True), ("list the team dashboards", "/api/saved_objects/_find?type=dashboard", False)):
        r = k.get(path)
        n = r.json().get("total") if r.status_code == 200 else None
        print(f"{'ok  ' if bool(n) == good else 'FAIL'} customer: {what:32} -> {r.status_code}, {n} dashboards")
    print("no account:", httpx.get(ES + "/cc-crimes/_count").status_code, "from Elasticsearch,", httpx.get(APP + "/api/forecast").status_code, "from the app")


def outage():
    compose = ["docker", "compose", "-f", os.path.join(ROOT, "infra", "docker-compose.yml")]
    es = httpx.Client(base_url=ES, auth=("elastic", env["ELASTIC_PASSWORD"]), timeout=30)
    app = httpx.Client(base_url=APP, timeout=60)
    password = json.load(open(os.path.join(ROOT, "app", "backend", "data", "demo_accounts.json")))["bot-city-1"]
    session = app.post("/api/login", json={"username": "bot-city-1", "password": password}).json()["session"]
    count = lambda: es.post("/cc-usage/_count", json={"query": {"term": {"session": session}}}).json()["count"]
    time.sleep(8)
    print("events of this session in Elasticsearch before:", count())
    subprocess.run([*compose, "stop", "elasticsearch"], capture_output=True)
    print("Elasticsearch stopped")
    codes = [app.post("/api/events", json={"event": "area_opened", "area": a}).status_code for a in range(1, 21)]
    print("20 events sent to the app, answers:", sorted(set(codes)), "| forecast while it is stopped:", app.get("/api/forecast").status_code)
    subprocess.run([*compose, "up", "-d", "--wait", "elasticsearch"], capture_output=True)
    print("Elasticsearch started again")
    t, n = time.time(), 0
    while time.time() - t < 240 and n < 21:
        time.sleep(5)
        try:
            n = count()
        except Exception:
            pass
    print(f"events of this session in Elasticsearch after {time.time() - t:.0f} s: {n} (1 login + 20 events = 21)", "ok" if n == 21 else "FAIL")


{"access": access, "outage": outage}[sys.argv[1]]()
