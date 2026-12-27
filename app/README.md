# Chicago Crime Hotspot Forecast app

Uses the week 3 Spark Random Forest (`spark_final_model.zip`) to forecast tomorrow's number of crimes in each of
Chicago's 77 community areas, with live history from the City of Chicago open data portal.

```
app/
  model/      forest.npz: the model as one file. On the local machine also the unzipped spark_final_model
  backend/    FastAPI: API + serves the frontend
  models/     newer versions made by retraining
  frontend/   plain HTML/JS (MapLibre 3D map, Chart.js), no build step
```

## Run

```bash
cd app/backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn main:app --port 8765
```
Open http://localhost:8765 (app) or http://localhost:8765/docs (API docs). Every data route needs a login: `.venv/bin/python manage.py demo` creates demo accounts.
With Elasticsearch, Kibana and the worker: `./start.sh` in the project folder.
The first start downloads about 200 days of crime counts and the area boundaries (~20 s), then caches them in `backend/cache/`.
The data is refreshed every 6 hours. If the portal is down, the cached copy is used.

Online version (Postgres, public view): `api/index.py`, `online_data.py` and `pipeline/online.py`; see `docs/progress.md`, step 10.

Tests: `.venv/bin/python -m pytest -q` (no network needed).

## How it works

- **Model without Spark** (`forest.py`): reads the node table in `model/data/*.parquet` (200 trees, 1.49 M nodes) and walks
  the trees with numpy (left when value <= threshold, the average of the trees, clipped at 0 like the notebook). Loads in ~3 s.
  Predicting 77 areas takes a few ms. No Java or PySpark needed.
- **Features** (`features.py`): the same 18 features as notebook cell 45 (lags, 7/30/90-day sums, trend, 30-day type shares,
  calendar, US federal holidays, covid flag).
- **Data** (`data_source.py`): one aggregate SoQL query on dataset `ijzp-q8t2` (the same data as the BigQuery table), turned into
  the 77 areas × days table with zero days filled in. The portal fills in the latest days slowly, so the "last complete day" is the
  last day whose city total is at least 60% of the 28-day median.

## API

| Route | |
|---|---|
| `GET /api/health` | data dates, cache age, refresh errors |
| `GET /api/model` | model settings + week 2 reference numbers |
| `GET /api/forecast?date=YYYY-MM-DD` | all 77 areas: predicted, last-week baseline, rank, top-10 flag. Default: the next-day forecast. Past dates = backtest with actual counts and the MAE |
| `GET /api/forecast/multi?start=YYYY-MM-DD&days=8` | today (default) and the following days, city total + top 10 per day. Rolling: days after the next day use predictions as history |
| `GET /api/forecast?date=` (future) | any day up to 45 days after the latest data, as a projection (`kind: projection`, `steps_ahead`) |
| `GET /api/forecast/past?end=YYYY-MM-DD&days=31` | known days: expected, reported and usual counts of all areas |
| `GET /api/areas/{id}/history?days=90` | actual vs one-day-ahead predicted, plus the forecast inputs |
| `GET /api/areas/{id}/hours?date=` | share of reported crimes per hour, last 365 days, weekdays or weekend |
| `GET /api/backtest` | MAE / RMSE / top-10 hit rate over all past days with history |
| `POST /api/predict` | `{"features": {...18...}}` or the history features + `"date"` → prediction |
| `GET /api/areas.geojson` | boundaries |
| `POST /api/refresh` | download fresh data now (administrator) |
| `POST /api/login`, `/api/logout`, `GET /api/me` | session |
| `POST /api/events` | usage event from a fixed list |
| `GET /api/admin/status`, `POST /api/admin/jobs...`, `/api/admin/models/{version}/activate` | model health, retraining, model switch (administrator) |

## Check on live data (3 Dec 2026)

Backtest over 2026-08-15 to 2026-11-23 (101 days, data the model never saw):

| | Model | Last-week baseline | progress.md reference (Jan–Aug 2026) |
|---|---|---|---|
| MAE | 2.39 | 3.23 | 2.41 / 3.29 |
| RMSE | 3.27 | 4.47 | 3.42 / 4.69 |
| Top-10 hit rate | 74.9% | 66.4% | 75.5% / 67.4% |

## Known differences from the notebook

- The portal query is aggregated, so two cleaning steps are skipped: removing duplicate case numbers (~0.01% of rows) and
  coordinates outside the Chicago box (10 rows in 3.2 M). Areas outside 1–77 and empty dates/areas are removed as in the notebook.
- Since 27 December 2026 each retrained model is compared with Spark's own predictions (largest difference 2e-14). For the first model this was not possible (no Java here). The live backtest matching the reference
  numbers, and a test against an independent slow tree walk, are the evidence that the tree reading is right.
