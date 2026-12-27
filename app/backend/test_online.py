"""The online mode: Postgres, visitors without an account, saved results. Needs an empty test database:

docker run --rm -d --name crime-test-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17-alpine
TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres .venv/bin/python -m pytest -q test_online.py
"""
import importlib
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

from test_api import fake_rows

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    os.environ.update(DATABASE_URL=URL, PUBLIC_VIEW="1", CACHE_DIR=str(tmp_path_factory.mktemp("cache")))
    import auth
    import main
    import models
    import store as db
    from online_data import OnlineData
    importlib.reload(auth)
    importlib.reload(main)
    store = db.open_store()
    store.run("DROP TABLE IF EXISTS sessions, users, predictions, models, jobs, kv, files")
    store.create()
    store.run("INSERT INTO models VALUES (?, 'model', '2026-12-03T09:49:00', '{}', NULL)", (models.BASE_MODEL,))
    auth.add_user(store, "boss", "correct horse 1", "Our team", "admin")
    data = OnlineData(store, fake_rows)
    data.refresh()
    data.publish()
    with TestClient(main.app, base_url="https://test") as c:
        c.main, c.store = main, store
        yield c
    for k in ("DATABASE_URL", "PUBLIC_VIEW"):
        os.environ.pop(k)


def test_visitors_see_the_forecast_but_not_the_administration(site):
    for path in ("/api/forecast", "/api/model", "/api/backtest", "/api/areas.geojson", "/api/areas/25/history", "/api/forecast/multi"):
        assert site.get(path).status_code == 200, path
    assert site.get("/").status_code == 200 and site.get("/api/me").json()["role"] == "guest"
    assert "s-maxage" in site.get("/api/forecast").headers["cache-control"]
    for method, path in (("GET", "/api/admin/status"), ("POST", "/api/admin/jobs"), ("POST", "/api/admin/jobs/1/approve"),
                         ("POST", "/api/admin/models/rf-2021-2025/activate"), ("POST", "/api/refresh")):
        assert site.request(method, path, json={"reason": "visitor"}).status_code == 401, path
    assert site.get("/admin", follow_redirects=False).headers["location"] == "/login"


def test_saved_result_equals_a_new_calculation(site):
    from service import Forecaster
    fc = site.main.state["forecaster"]
    fc.ensure()
    copy = Forecaster(fc.model, fc.data)
    assert copy.restore(fc.snapshot())
    np.testing.assert_array_equal(copy.pred, fc.pred)
    assert copy.feats == fc.feats and [p["features"] for p in copy.proj] == [p["features"] for p in fc.proj]
    assert [p["date"] for p in copy.proj] == [p["date"] for p in fc.proj]
    saved = fc.snapshot()
    fc.data.fetched_at += 1
    assert not copy.restore(saved)                     # made from other data
    fc.data.fetched_at -= 1


def test_retraining_and_switch(site):
    main, store = site.main, site.store
    assert site.post("/api/login", json={"username": "boss", "password": "correct horse 1"}).status_code == 200
    job = site.post("/api/admin/jobs", json={"reason": "test"}).json()
    assert job["status"] == "waiting" and site.post("/api/admin/jobs", json={"reason": "again"}).status_code == 409
    assert site.get("/api/health").json()["work"] is False
    assert site.post(f"/api/admin/jobs/{job['id']}/approve").json()["status"] == "approved"
    assert site.get("/api/health").json()["work"] is True
    import models
    models.upload(store, "new", main.state["model"])                       # what the job does after training
    store.run("INSERT INTO models VALUES ('new', 'models/new', '2026-12-27T00:00:00', '{}', NULL)")
    store.move_job(job["id"], ("approved",), "trained", model_version="new")
    before = site.get("/api/forecast").json()["city_predicted"]
    assert site.post("/api/admin/models/new/activate").json()["previous"] == "rf-2021-2025"
    assert store.one("SELECT status FROM jobs WHERE id = ?", (job["id"],))["status"] == "activated"
    assert site.get("/api/forecast").json()["city_predicted"] == before     # the same model under another name
    store.put("active_model", "rf-2021-2025")                               # another copy of the server switches back
    main.state["synced"] = 0
    assert site.get("/api/health").json()["model_version"] == "rf-2021-2025"
    assert store.save_forecast("new", main.state["data"].end, main.state["forecaster"].proj) == 0      # never rewritten
    assert site.get("/api/admin/status").json()["online"] is True
