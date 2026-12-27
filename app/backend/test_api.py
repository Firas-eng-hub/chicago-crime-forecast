"""API tests with fake portal data (no network)."""
import datetime as dt
import importlib
import json
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient


def fake_rows(start):
    rng = np.random.default_rng(1)
    rows = []
    for k in range((dt.date.today() - start).days + 1):
        day = (start + dt.timedelta(days=k)).isoformat() + "T00:00:00.000"
        for area in range(1, 78):
            n = int(rng.poisson(3 + area % 20))
            if n:
                rows.append({"community_area": str(area), "day": day, "primary_type": "THEFT", "domestic": False, "n": str(n)})
    return rows


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    cache = tmp_path_factory.mktemp("cache")
    geo = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"area": a, "name": f"Area {a}"}, "geometry": None} for a in range(1, 78)]}
    (cache / "areas.geojson").write_text(json.dumps(geo))
    os.environ["CACHE_DIR"] = str(cache)
    os.environ["NO_BACKGROUND_REFRESH"] = "1"
    os.environ["DATA_DIR"], os.environ["LOG_DIR"] = str(cache / "data"), str(cache / "logs")
    import data_source
    original = data_source.CrimeData.__init__.__defaults__
    data_source.CrimeData.__init__.__defaults__ = (fake_rows,)
    import auth
    import main
    importlib.reload(main)
    with TestClient(main.app) as c:
        auth.add_user(main.state["store"], "boss", "correct horse 1", "Our team", "admin")
        auth.add_user(main.state["store"], "cop", "correct horse 2", "Demo Police", "customer")
        c.logs = cache / "logs"
        assert c.post("/api/login", json={"username": "boss", "password": "correct horse 1"}).status_code == 200
        yield c
    data_source.CrimeData.__init__.__defaults__ = original


def test_health(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["model_trees"] == 200


def test_forecast(client):
    r = client.get("/api/forecast").json()
    assert r["kind"] == "forecast" and len(r["areas"]) == 77
    assert sum(a["hotspot"] for a in r["areas"]) == 10
    assert all(a["predicted"] >= 0 for a in r["areas"])
    assert sorted(a["rank"] for a in r["areas"]) == list(range(1, 78))


def test_backtest_day_and_bad_dates(client):
    first = client.get("/api/forecast").json()["first_date"]
    r = client.get(f"/api/forecast?date={first}").json()
    assert r["kind"] == "backtest" and "mae" in r and "actual" in r["areas"][0]
    assert client.get("/api/forecast?date=2000-01-01").status_code == 400
    assert client.get("/api/forecast?date=nope").status_code == 400


def test_multi_history_backtest(client):
    m = client.get("/api/forecast/multi?days=3").json()
    assert [d["step"] for d in m["days"]] == [1, 2, 3]
    h = client.get("/api/areas/25/history?days=30").json()
    assert len(h["dates"]) == len(h["actual"]) == len(h["predicted"]) == 30 and len(h["features"]) == 18
    assert client.get("/api/areas/99/history").status_code == 404
    b = client.get("/api/backtest").json()
    assert b["model"]["mae"] > 0


def test_projection_today_and_week(client):
    today = dt.date.today()
    nxt = dt.date.fromisoformat(client.get("/api/forecast").json()["forecast_date"])
    r = client.get(f"/api/forecast?date={(nxt + dt.timedelta(days=3)).isoformat()}").json()
    assert r["kind"] == "projection" and r["steps_ahead"] == 4 and len(r["areas"]) == 77
    m = client.get("/api/forecast/multi?days=8").json()
    assert m["days"][0]["date"] == max(today, dt.date.fromisoformat(r["forecast_date"])).isoformat()
    assert len(m["days"]) == 8 and len(m["days"][0]["top10"]) == 10
    assert client.get(f"/api/forecast?date={r['last_date']}").status_code == 200
    late = dt.date.fromisoformat(r["last_date"]) + dt.timedelta(days=1)
    assert client.get(f"/api/forecast?date={late.isoformat()}").status_code == 400


def test_predict(client):
    feats = dict(lag_1=10, lag_7=10, sum_7=70, sum_30=300, sum_90=900, trend_7_30=1.0, share_theft=0.25, share_battery=0.18,
                 share_criminal_damage=0.1, share_narcotics=0.03, share_assault=0.09, share_domestic=0.18)
    r = client.post("/api/predict", json={"features": feats, "date": "2026-11-24"})
    assert r.status_code == 200 and r.json()["prediction"] > 0
    assert client.post("/api/predict", json={"features": feats}).status_code == 422


# ---------------------------------------------------------------- accounts, logs, saved forecasts, retraining

def lines(client, name):
    return [json.loads(x) for x in (client.logs / f"{name}.jsonl").read_text().splitlines()]


@pytest.fixture
def customer(client):
    c = TestClient(client.app)      # same running app, separate cookies
    assert c.post("/api/login", json={"username": "cop", "password": "correct horse 2"}).status_code == 200
    return c


def test_login_is_required(client):
    anonymous = TestClient(client.app)
    for path in ("/api/forecast", "/api/model", "/api/backtest", "/api/areas.geojson", "/api/me", "/api/admin/status"):
        assert anonymous.get(path).status_code == 401, path
    assert anonymous.post("/api/events", json={"event": "page_opened"}).status_code == 401
    assert anonymous.get("/", follow_redirects=False).headers["location"] == "/login"
    assert anonymous.get("/api/health").status_code == 200


def test_every_data_route_is_protected(client):
    open_routes = {"/api/health", "/api/login", "/api/logout"}
    anonymous = TestClient(client.app)
    for path, methods in client.get("/openapi.json").json()["paths"].items():
        for method in methods:
            if path not in open_routes:
                url = path.format(area=1, job_id=1, decision="approve", version="x")
                assert anonymous.request(method, url, json={}).status_code == 401, (method, path)


def test_customer_cannot_administrate(customer):
    assert customer.get("/api/forecast").status_code == 200
    assert customer.get("/api/admin/status").status_code == 403
    assert customer.post("/api/refresh").status_code == 403
    assert customer.post("/api/admin/models/rf-2021-2025/activate").status_code == 403


def test_wrong_passwords_lock_the_name(client):
    c = TestClient(client.app)
    codes = [c.post("/api/login", json={"username": "nobody", "password": "x"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_logout(client):
    c = TestClient(client.app)
    c.post("/api/login", json={"username": "cop", "password": "correct horse 2"})
    token = c.cookies["crime_session"]
    c.post("/api/logout")
    assert c.get("/api/me", headers={"Cookie": f"crime_session={token}"}).status_code == 401


def test_events_and_request_logs(client, customer):
    assert customer.post("/api/events", json={"event": "area_opened", "area": 25}).status_code == 204
    assert customer.post("/api/events", json={"event": "area_opened", "area": 99}).status_code == 422
    assert customer.post("/api/events", json={"event": "my name is Bob"}).status_code == 422
    last = [e for e in lines(client, "events") if e["event"] == "area_opened"][-1]
    assert last["area"] == 25 and last["org"] == "Demo Police" and last["account_id"].startswith("acc_")
    customer.get("/api/areas/25/history?days=30")
    request = [r for r in lines(client, "app") if r["kind"] == "request"][-1]
    assert request["route"] == "/api/areas/{area}/history" and request["status"] == 200 and request["duration_ms"] > 0
    raw = (client.logs / "app.jsonl").read_text() + (client.logs / "events.jsonl").read_text()
    assert "correct horse" not in raw and '"cop"' not in raw and '"boss"' not in raw     # no passwords, no usernames


def test_forecast_reaches_45_days_and_is_saved(client):
    import main
    r = client.get("/api/forecast").json()
    assert (dt.date.fromisoformat(r["last_date"]) - dt.date.fromisoformat(r["latest_data"])).days == 45
    rows = main.state["store"].all("SELECT days_ahead, count(*) AS n FROM predictions GROUP BY days_ahead")
    assert len(rows) == 45 and all(x["n"] == 77 for x in rows)
    assert main.state["store"].save_forecast("rf-2021-2025", main.state["data"].end, main.state["forecaster"].proj) == 0   # never rewritten


def test_retraining_needs_two_decisions(client):
    import main
    store = main.state["store"]
    job = client.post("/api/admin/jobs", json={"reason": "test"}).json()
    assert job["status"] == "waiting"
    assert client.post("/api/admin/jobs", json={"reason": "again"}).status_code == 409
    assert client.post(f"/api/admin/jobs/{job['id']}/approve").json()["status"] == "approved"
    assert client.post(f"/api/admin/jobs/{job['id']}/approve").status_code == 409
    store.run("INSERT INTO models VALUES ('new', 'model', '2026-12-27T00:00:00', '{}', NULL)")     # stands for a trained model
    store.move_job(job["id"], ("approved",), "trained", model_version="new")
    assert client.get("/api/health").json()["model_version"] == "rf-2021-2025"                     # still the old one
    assert client.post("/api/admin/models/new/activate").json()["previous"] == "rf-2021-2025"
    assert client.get("/api/health").json()["model_version"] == "new"
    assert client.get("/api/forecast").status_code == 200
    assert store.one("SELECT status FROM jobs WHERE id = ?", (job["id"],))["status"] == "activated"
    assert client.post("/api/admin/models/rf-2021-2025/activate").status_code == 200               # rollback
    assert client.post("/api/admin/models/nope/activate").status_code == 404


def test_usual_level(client):
    r = client.get("/api/forecast").json()
    assert abs(sum(a["usual"] for a in r["areas"]) - r["city_usual"]) < 0.2
    import main
    counts, data = main.state["data"].counts, main.state["data"]
    assert r["areas"][24]["usual"] == round(float(counts[24, -28:, 0].mean()), 3)
    past = client.get(f"/api/forecast?date={r['first_date']}").json()             # a past day: only the days before it
    i = data.day_index(dt.date.fromisoformat(r["first_date"]))
    assert past["areas"][24]["usual"] == round(float(counts[24, i - 28:i, 0].mean()), 3)
    assert len(client.get("/api/forecast/multi?days=3").json()["usual"]) == 77


def test_busy_hours(client):
    import hours
    import main
    assert client.get("/api/areas/25/hours").status_code == 404                   # nothing downloaded yet
    rows = [{"community_area": str(a), "dow": str(d), "hour": str(h), "n": "50" if 16 <= h < 20 and d in (0, 6) else "10"}
            for a in (24, 25) for d in range(7) for h in range(24)] + [{"community_area": "0", "dow": "1", "hour": "1", "n": "5"}]
    store, last = main.state["store"], main.state["data"].end
    assert hours.refresh(store, last, lambda a, b: rows) and not hours.refresh(store, last, lambda a, b: 1 / 0)     # still fresh
    saturday = client.get("/api/areas/25/hours?date=2026-12-26").json()
    assert saturday["days"] == "weekend" and saturday["busiest"]["from"] == 16 and saturday["busiest"]["to"] == 20
    assert abs(sum(saturday["share"]) - 1) < 0.01 and client.get("/api/areas/25/hours?date=2026-12-23").json()["days"] == "weekday"
    assert client.get("/api/areas/3/hours").json()["crimes"] == 0 and client.get("/api/areas/78/hours").status_code == 404
    assert not hours.refresh(store, last + dt.timedelta(days=9), lambda a, b: 1 / 0) and store.get("hours")          # a failure keeps the old ones


def test_past_days_equal_the_single_days(client):
    r = client.get("/api/forecast").json()
    p = client.get("/api/forecast/past?days=31").json()
    assert len(p["days"]) == 31 and p["days"][-1]["date"] == r["latest_data"]
    for d in (p["days"][0], p["days"][-1]):
        one = client.get(f"/api/forecast?date={d['date']}").json()
        assert d["areas"] == [a["predicted"] for a in one["areas"]] and d["actual"] == [a["actual"] for a in one["areas"]]
        assert d["usual"] == [a["usual"] for a in one["areas"]]
        assert (d["city_predicted"], d["city_actual"], d["city_usual"], d["top10_hits"]) == tuple(one[k] for k in ("city_predicted", "city_actual", "city_usual", "top10_hits"))
    first = client.get(f"/api/forecast/past?days=31&end={r['first_date']}").json()["days"]
    assert [d["date"] for d in first] == [r["first_date"]]
    assert client.get("/api/forecast/past?end=2000-01-01").status_code == 400
