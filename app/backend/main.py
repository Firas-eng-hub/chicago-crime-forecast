"""Chicago Crime Hotspot Forecast: API + static frontend.

Run:  uvicorn main:app --reload   (from app/backend)
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time
import traceback
from contextlib import asynccontextmanager
from typing import Literal

import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import auth
from areas import area_names, load_areas
from data_source import REFRESH_SECONDS, CrimeData
from features import FEATURES, time_features
import hours
import models
from forest import SparkForest
from logs import app_log, usage_event
from service import MAX_AHEAD, Forecaster
from store import open_store

logging.basicConfig(level=logging.INFO)
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.environ.get("CACHE_DIR", os.path.join(HERE, "cache"))
FRONTEND_DIR = os.path.join(HERE, "..", "frontend")
MODEL_DIR, BASE_MODEL = models.MODEL_DIR, models.BASE_MODEL
ONLINE = bool(os.environ.get("DATABASE_URL"))     # online: Postgres, and pipeline/online.py does the background work
SYNC_SECONDS = 30
TOP_K = 10
SIGNED_IN = [Depends(auth.current_user)]
ADMIN = [Depends(auth.admin_user)]

# Reference numbers from progress.md (week 2 final model, January-August 2026)
REFERENCE = {
    "demo_2026": {"mae": 2.4141, "baseline_mae": 3.2885, "rmse": 3.4183, "top10_hit_rate": 0.755, "baseline_hit_rate": 0.674},
    "walkforward_2019_2025": {"rf_mae": 2.4340, "gbt_mae": 2.4252, "baseline_mae": 3.3395, "rf_hit_rate": 0.745},
}

state: dict = {}


def background_refresh():
    while True:
        try:
            refresh_data()
            hours.refresh(state["store"], state["data"].end)
            state["forecaster"].ensure()     # also saves the new forecast, even if nobody opens the app
        except Exception as e:
            logging.warning("refresh failed: %s", e)
            app_log("error", "error", where="background refresh", error=str(e))
        time.sleep(600)


def refresh_data(force: bool = False):
    data, t = state["data"], time.time()
    before, old_error = data.version, data.error
    data.refresh(force=force)
    if data.version != before:
        app_log("refresh", ok=True, duration_ms=round(1000 * (time.time() - t)), latest_data=data.end.isoformat(),
                data_age_days=(dt.date.today() - data.end).days)
    elif data.error and data.error != old_error:
        app_log("refresh", "error", ok=False, error=data.error)


def load_model(version: str) -> SparkForest:
    try:
        return models.load(state["store"], version)
    except KeyError:
        raise HTTPException(404, "unknown model version")


def save_forecast(fc: Forecaster):
    """Every forecast is stored with its date, days ahead and model version, to be compared with reality later."""
    n = state["store"].save_forecast(state["model_version"], fc.data.end, fc.proj)
    if n:
        app_log("forecast_saved", rows=n, latest_data=fc.data.end.isoformat(), model_version=state["model_version"])


def saved_snapshot() -> bytes | None:
    return state["store"].get_file("forecast/" + state["model_version"])


def save_snapshot(fc: Forecaster):
    """Online, after a model switch: the result is kept for the other copies of the server."""
    save_forecast(fc)
    state["store"].put_file("forecast/" + state["model_version"], fc.snapshot())


def start():
    store = state["store"] = open_store()
    if not ONLINE:
        with open(os.path.join(MODEL_DIR, "model_info.json")) as f:
            store.run("INSERT INTO models VALUES (?, 'model', ?, ?, NULL) ON CONFLICT DO NOTHING",
                      (BASE_MODEL, "2026-12-03T09:49:00", json.dumps(json.load(f))))
    state["model_version"] = store.get("active_model", BASE_MODEL)
    state["model"] = load_model(state["model_version"])
    if ONLINE:
        from online_data import OnlineData
        state["data"] = OnlineData(store)
    else:
        state["data"] = CrimeData(os.path.join(CACHE_DIR, "history.json"))
    state["forecaster"] = Forecaster(state["model"], state["data"], on_rebuild=save_snapshot if ONLINE else save_forecast,
                                     find_saved=saved_snapshot if ONLINE else None)
    state["geo"], state["names"] = None, {}
    ensure_areas()
    if state["data"].counts is None:
        refresh_data()                   # first run: wait for the data
    if not ONLINE and os.environ.get("NO_BACKGROUND_REFRESH") != "1":
        threading.Thread(target=background_refresh, daemon=True).start()
    app_log("start", model_version=state["model_version"])
    state["synced"] = time.time()


start_lock = threading.Lock()


def prepare():
    """Starts once. Online it also follows changes made by the scheduled job or by another copy of the server."""
    if "synced" in state and not (ONLINE and time.time() - state["synced"] > SYNC_SECONDS):
        return
    with start_lock:
        if "synced" not in state:
            start()
        elif ONLINE and time.time() - state["synced"] > SYNC_SECONDS:
            state["synced"] = time.time()
            state["data"].reload()
            version = state["store"].get("active_model", BASE_MODEL)
            if version != state["model_version"]:
                state["model"], state["model_version"] = load_model(version), version
                state["forecaster"].use_model(state["model"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.pop("synced", None)
    prepare()
    yield


app = FastAPI(title="Chicago Crime Hotspot Forecast API", version="1.0",
              description="Next-day crime counts for Chicago's 77 community areas, from the Spark Random Forest (week 3).",
              lifespan=lifespan)


CACHED = ("/api/forecast", "/api/areas", "/api/backtest", "/api/model")


@app.middleware("http")
async def observe(request: Request, call_next):
    """Reads the session cookie, then logs every request with its route, status, duration and account."""
    path, t = request.url.path, time.perf_counter()
    request.state.user = None
    if path.startswith("/static"):
        return await call_next(request)
    await run_in_threadpool(prepare)
    request.state.user = await run_in_threadpool(auth.user_of, state["store"], request.cookies.get(auth.COOKIE))
    status, failure = 500, {}
    try:
        response = await call_next(request)
        status = response.status_code
        if auth.PUBLIC_VIEW and request.method == "GET" and status == 200 and path.startswith(CACHED):
            response.headers["Cache-Control"] = "public, max-age=0, s-maxage=300"      # the same answer for everybody
        return response
    except Exception as e:
        failure = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-3000:]}
        return JSONResponse({"detail": "Something went wrong on the server."}, status_code=500)
    finally:
        user = request.state.user or {}
        route = request.scope.get("route")
        app_log("request", "error" if status >= 500 else "warning" if status >= 400 else "info",
                method=request.method, route=getattr(route, "path", "(unknown)"), status=status,
                duration_ms=round(1000 * (time.perf_counter() - t), 1), account_id=user.get("account_id"), org=user.get("org"),
                role=user.get("role"), session=user.get("session"), synthetic=bool(user.get("synthetic")), **failure)


def ensure_areas() -> bool:
    """Loads the boundaries (and names) once; tried again on later requests if the portal was down."""
    if state.get("geo") is None:
        try:
            state["geo"] = load_areas(os.path.join(CACHE_DIR, "areas.geojson"))
            state["names"] = area_names(state["geo"])
        except Exception as e:
            logging.warning("area boundaries not available: %s", e)
    return state["geo"] is not None


def name(area: int) -> str:
    return state["names"].get(area, f"Area {area}")


def parse_day(value: str | None) -> dt.date | None:
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD")


def ranked(pred: np.ndarray) -> np.ndarray:
    """Rank 1 = highest prediction; ties go to the lower area number (like the notebook)."""
    order = np.lexsort((np.arange(len(pred)), -pred))
    rank = np.empty(len(pred), dtype=int)
    rank[order] = np.arange(1, len(pred) + 1)
    return rank


# ---------------------------------------------------------------- API

@app.get("/api/health")
def health():
    data = state["data"]
    return {
        "status": "ok" if data.counts is not None else "no data",
        "model_trees": state["model"].n_trees,
        "model_version": state["model_version"],
        "data_from": data.start.isoformat() if data.start else None,
        "last_complete_day": data.end.isoformat() if data.end else None,
        "forecast_day": state["forecaster"].forecast_day.isoformat() if data.end else None,
        "fetched_at": dt.datetime.fromtimestamp(data.fetched_at).isoformat(timespec="seconds") if data.fetched_at else None,
        "refresh_error": data.error,
        **({"work": work_waiting()} if ONLINE else {}),
    }


def work_waiting() -> bool:
    """Asked by the scheduled job, so that it only does the heavy part when needed."""
    return time.time() - state["data"].fetched_at > REFRESH_SECONDS or bool(state["store"].one("SELECT 1 AS x FROM jobs WHERE status = 'approved'"))


@app.get("/api/model", dependencies=SIGNED_IN)
def model_info():
    m = state["model"]
    return {"info": m.info, "spark": {"class": m.metadata["class"], "sparkVersion": m.metadata["sparkVersion"],
                                      "params": m.metadata["paramMap"]}, "nodes": m.n_nodes, "reference": REFERENCE}


@app.get("/api/forecast", dependencies=SIGNED_IN)
def forecast(date: str | None = Query(None, description="YYYY-MM-DD; default: the day after the latest complete day. "
                                     "Past days are backtests; days after the next day are rolling projections (up to 45 days)")):
    fc: Forecaster = state["forecaster"]
    fc.ensure()
    day = parse_day(date) or fc.forecast_day
    try:
        t = fc.day_table(day)
    except ValueError as e:
        raise HTTPException(400, str(e))
    rank = ranked(t["pred"])
    usual = fc.usual(day)
    areas = []
    for a in range(77):
        row = {"area": a + 1, "name": name(a + 1), "predicted": round(float(t["pred"][a]), 3),
               "baseline": float(t["baseline"][a]), "rank": int(rank[a]), "hotspot": bool(rank[a] <= TOP_K),
               "usual": round(float(usual[a]), 3)}
        if t["actual"] is not None:
            row["actual"] = float(t["actual"][a])
        areas.append(row)
    kind = "backtest" if t["step"] == 0 else ("forecast" if t["step"] == 1 else "projection")
    out = {"date": day.isoformat(), "kind": kind, "steps_ahead": t["step"],
           "first_date": fc.first_day.isoformat(), "forecast_date": fc.forecast_day.isoformat(),
           "last_date": fc.last_day.isoformat(), "latest_data": fc.data.end.isoformat(),
           "city_predicted": round(float(t["pred"].sum()), 1), "city_usual": round(float(usual.sum()), 1),
           "areas": areas}
    if t["actual"] is not None:
        top_a = set(np.lexsort((np.arange(77), -t["actual"]))[:TOP_K])
        top_p = set(np.where(rank <= TOP_K)[0])
        out["city_actual"] = float(t["actual"].sum())
        out["mae"] = float(np.abs(t["pred"] - t["actual"]).mean())
        out["baseline_mae"] = float(np.abs(t["baseline"] - t["actual"]).mean())
        out["top10_hits"] = len(top_a & top_p)
    return out


@app.get("/api/forecast/multi", dependencies=SIGNED_IN)
def forecast_multi(start: str | None = Query(None, description="YYYY-MM-DD, default today (or the next-day forecast if later)"),
                   days: int = Query(8, ge=1, le=MAX_AHEAD)):
    fc: Forecaster = state["forecaster"]
    fc.ensure()
    begin = parse_day(start) or max(dt.date.today(), fc.forecast_day)
    begin = max(begin, fc.forecast_day)
    first = fc.steps_ahead(begin)
    steps = fc.proj[first - 1:first - 1 + days]
    if not steps:
        raise HTTPException(400, f"start must be on or before {fc.last_day}")
    out = []
    for s in steps:
        rank = ranked(s["pred"])
        top = [int(a) + 1 for a in np.argsort(rank)[:TOP_K]]
        out.append({"date": s["date"].isoformat(), "step": s["step"], "city_predicted": round(float(s["pred"].sum()), 1),
                    "top10": [{"area": a, "name": name(a), "predicted": round(float(s["pred"][a - 1]), 2)} for a in top],
                    "areas": [round(float(p), 3) for p in s["pred"]]})
    return {"usual": [round(float(x), 3) for x in fc.usual(fc.forecast_day)],
            "latest_data": fc.data.end.isoformat(), "today": dt.date.today().isoformat(),
            "note": "step = days after the latest complete data. Step 1 is a true next-day forecast; later steps feed "
                    "predictions back in as history, so they are smoother and less reliable.",
            "days": out}


@app.get("/api/forecast/past", dependencies=SIGNED_IN)
def forecast_past(end: str | None = Query(None, description="YYYY-MM-DD, last day to show; default: the latest complete day"),
                  days: int = Query(31, ge=1, le=60)):
    """Known days: what the model expected one day ahead, and what was reported."""
    fc: Forecaster = state["forecaster"]
    fc.ensure()
    last = min(parse_day(end) or fc.data.end, fc.data.end)
    if last < fc.first_day:
        raise HTTPException(400, f"end must be on or after {fc.first_day}")
    out, day = [], max(fc.first_day, last - dt.timedelta(days=days - 1))
    while day <= last:
        t, usual = fc.day_table(day), fc.usual(day)
        top = [set(np.where(ranked(x) <= TOP_K)[0]) for x in (t["pred"], t["actual"])]
        out.append({"date": day.isoformat(), "step": 0, "city_predicted": round(float(t["pred"].sum()), 1), "city_actual": float(t["actual"].sum()),
                    "city_usual": round(float(usual.sum()), 1), "top10_hits": len(top[0] & top[1]), "areas": [round(float(x), 3) for x in t["pred"]],
                    "actual": [float(x) for x in t["actual"]], "usual": [round(float(x), 3) for x in usual]})
        day += dt.timedelta(days=1)
    return {"latest_data": fc.data.end.isoformat(), "days": out}


@app.get("/api/areas/{area}/history", dependencies=SIGNED_IN)
def history(area: int, days: int = Query(90, ge=7, le=365)):
    if not 1 <= area <= 77:
        raise HTTPException(404, "area must be 1-77")
    fc: Forecaster = state["forecaster"]
    out = fc.area_history(area, days)
    out["area"], out["name"] = area, name(area)
    out["features"] = {k: round(float(v), 4) for k, v in fc.features_for(fc.forecast_day)[area - 1].items()}
    return out


@app.get("/api/areas/{area}/hours", dependencies=SIGNED_IN)
def busy_hours(area: int, date: str | None = Query(None, description="YYYY-MM-DD; weekdays and weekends have different hours")):
    if not 1 <= area <= 77:
        raise HTTPException(404, "area must be 1-77")
    saved = state["store"].get("hours")
    if not saved:
        raise HTTPException(404, "The hours are not downloaded yet.")
    return hours.profile(saved, area, parse_day(date) or dt.date.today())


@app.get("/api/backtest", dependencies=SIGNED_IN)
def backtest():
    return {**state["forecaster"].backtest(), "reference": REFERENCE}


class PredictRequest(BaseModel):
    features: dict[str, float] = Field(..., description="All 18 features, or the 11 history features plus 'date' via the date field")
    date: str | None = Field(None, description="If given, the time features (dow, month, ...) are computed from this date")


@app.post("/api/predict", dependencies=SIGNED_IN)
def predict(req: PredictRequest):
    feats = dict(req.features)
    if req.date:
        feats.update(time_features(parse_day(req.date)))
    missing = [f for f in FEATURES if f not in feats]
    if missing:
        raise HTTPException(422, f"missing features: {missing}")
    x = np.array([[feats[f] for f in state["model"].features]])
    return {"prediction": round(float(state["model"].predict(x)[0]), 4), "features": {f: feats[f] for f in FEATURES}}


@app.get("/api/areas.geojson", dependencies=SIGNED_IN)
def areas_geojson():
    if not ensure_areas():
        raise HTTPException(503, "area boundaries not available")
    return JSONResponse(state["geo"])


@app.post("/api/refresh", dependencies=ADMIN)
def refresh():
    if ONLINE:
        raise HTTPException(409, "Online, the data is downloaded by the scheduled job.")
    refresh_data(force=True)
    return health()


# ---------------------------------------------------------------- accounts and usage

class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


@app.post("/api/login")
def login(body: Login, response: Response):
    try:
        token, user = auth.login(state["store"], body.username.strip(), body.password)
    except HTTPException as e:
        app_log("auth", "warning", action="login_failed", status=e.status_code)
        raise
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_SECONDS, httponly=True, samesite="lax",
                        secure=os.environ.get("COOKIE_SECURE") == "1")
    usage_event("login", user)
    return user


@app.post("/api/logout")
def logout(request: Request, response: Response):
    if request.state.user:
        usage_event("logout", request.state.user)
    auth.logout(state["store"], request.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user: dict = Depends(auth.current_user)):
    return user


class UsageEvent(BaseModel):
    """Only these events and values are accepted, so nothing personal can end up in the logs."""
    event: Literal["page_opened", "area_opened", "date_chosen", "view_changed", "range_changed", "whatif_used", "timelapse_played", "area_saved"]
    area: int | None = Field(None, ge=1, le=77)
    date: dt.date | None = None
    value: Literal["predicted", "usual", "actual", "error", "week", "month", "past", "coming"] | None = None


@app.post("/api/events", status_code=204)
def event(body: UsageEvent, user: dict = Depends(auth.current_user)):
    extra = {"area": body.area, "area_name": name(body.area) if body.area else None, "value": body.value}
    if user["role"] == "guest":
        return
    if body.date:
        extra.update(chosen_date=body.date.isoformat(), days_from_today=(body.date - dt.date.today()).days)
    usage_event(body.event, user, **extra)


# ---------------------------------------------------------------- administration: model health and retraining

@app.get("/api/admin/status", dependencies=ADMIN)
def admin_status():
    store = state["store"]
    models = store.all("SELECT version, created_at, info, comparison FROM models ORDER BY created_at DESC")
    for m in models:
        m["info"], m["comparison"] = json.loads(m["info"]), json.loads(m["comparison"]) if m["comparison"] else None
        m["active"] = m["version"] == state["model_version"]
    saved = store.one("SELECT count(*) AS n, count(DISTINCT origin) AS runs FROM predictions")
    return {"active_model": state["model_version"], "models": models, "health": store.get("model_health"),
            "jobs": store.all("SELECT * FROM jobs ORDER BY id DESC LIMIT 20"), "saved_forecasts": saved,
            "worker_seen": store.get("worker_seen"), "online": ONLINE}


class JobRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@app.post("/api/admin/jobs")
def request_training(body: JobRequest, user: dict = Depends(auth.admin_user)):
    job = state["store"].request_job(body.reason, "manual")
    if not job:
        raise HTTPException(409, "There is already an open retraining request.")
    app_log("retraining", action="requested", job=job["id"], account_id=user["account_id"])
    return job


@app.post("/api/admin/jobs/{job_id}/{decision}")
def decide(job_id: int, decision: Literal["approve", "reject"], user: dict = Depends(auth.admin_user)):
    states, to = (("waiting",), "approved") if decision == "approve" else (("waiting", "trained"), "rejected")
    if not state["store"].move_job(job_id, states, to, decided_by=user["account_id"]):
        raise HTTPException(409, "This request has already moved on. Reload the page.")
    app_log("retraining", action=to, job=job_id, account_id=user["account_id"])
    return {"id": job_id, "status": to}


@app.post("/api/admin/models/{version}/activate")
def activate(version: str, user: dict = Depends(auth.admin_user)):
    """Switches the live model. Old versions are kept, so switching back works the same way."""
    store = state["store"]
    model, previous = load_model(version), state["model_version"]
    store.put("active_model", version)
    state["model"], state["model_version"] = model, version
    state["forecaster"].use_model(model)
    if ONLINE:
        state["forecaster"].ensure()     # visitors do not wait for the new forecast
    store.run("UPDATE jobs SET status = 'activated', updated_at = ?, decided_by = ? WHERE model_version = ? AND status = 'trained'",
              (dt.datetime.now().isoformat(timespec="seconds"), user["account_id"], version))
    app_log("model", action="activated", model_version=version, previous=previous, account_id=user["account_id"])
    return {"active_model": version, "previous": previous}


# ---------------------------------------------------------------- frontend
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


def page(file: str) -> FileResponse:
    return FileResponse(os.path.join(FRONTEND_DIR, file), headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
def index(request: Request):
    return page("index.html") if request.state.user or auth.PUBLIC_VIEW else RedirectResponse("/login", 303)


@app.get("/login", include_in_schema=False)
def login_page(request: Request):
    return RedirectResponse("/", 303) if request.state.user else page("login.html")


@app.get("/admin", include_in_schema=False)
def admin_page(request: Request):
    user = request.state.user
    if not user or user["role"] != "admin":
        return RedirectResponse("/" if user else "/login", 303)
    return page("admin.html")
