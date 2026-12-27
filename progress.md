# Chicago Crime Hotspot Forecasting — Progress

Last updated: 27 December 2026. The newest work is described in `docs/progress.md`.

## Status

| Week | Task | Status |
|---|---|---|
| W2 | Cleaning, preparation, Random Forest and GBT in scikit-learn, walk-forward validation | **Done**, run on the real Kaggle data |
| W3 | Same pipeline in PySpark, local mode | **Done**, full run on Kaggle on 17 November 2026, within 0.25% of W2 for Random Forest |
| W4 | Spark on several machines | Not started |
| W5 | Results stored in Elasticsearch (one node) | **Done**, 27 December 2026 |
| W6 | Elasticsearch on several machines | Skipped by choice (one machine) |
| W7 | Kibana dashboards | **Done**, 27 December 2026 |
| Extra | Logs, usage tracking, retraining with approval, new app design | **Done**, 27 December 2026 |
| Extra | Web app with the Spark model (API + frontend), live data | **Done**, 3 December 2026 |

Files in this folder:

- `chicago_crime_hotspots.ipynb`: the W2 notebook.
- `chicago_crime_hotspots_spark.ipynb`: the W3 Spark notebook.
- `Chicago Crime Hotspot Forecasting — Project Guide.pdf`: the guide.
- `progress.md`: this file.
- `spark_final_model.zip`: the final Spark model (Random Forest), downloaded from Kaggle.
- `docs/`: steps, decisions, screenshots and test outputs of the latest work.
- `report/`: the report (PDF and LaTeX), only on the local machine.
- `api/`, `vercel.json`, `.github/`: the public website (https://chicago-crime-forecast.vercel.app) and its hourly job.
- `infra/`, `pipeline/`, `tools/`, `start.sh`: Elasticsearch and Kibana, data and retraining, demo traffic, start command.
- `app/`: the web app that uses the model (backend, API, frontend), see the section at the end.

## W2 conclusion

- **GBT has the lowest average MAE (2.4252), but Random Forest (2.4340) is only 0.36% behind.** By the rule fixed in advance (within 1%, keep the simpler model), Random Forest is the chosen model.
- **Both models beat the "same day last week" baseline (MAE 3.3395) by about 27%**, in every year and in all 77 areas. The improvement is stable, between 26.8% and 27.9% per year.
- **The hotspots are found more often:** the top-10 hit rate goes from 66.1% (baseline) to 74.5% (Random Forest).
- **2020 did not give the MAE peak the guide expected.** MAE fell in 2020 and 2021 because crime itself fell. The shock shows elsewhere: 2020 has the highest RMSE (big single-day misses), the lowest hit rate (71.0%, against 76.7% in 2019) and the smallest improvement over the baseline.
- **No sign of serious overfitting:** test MAE is at most 19% above training MAE for Random Forest and 10% for GBT.

## Reference numbers (the Spark version must give almost the same)

Source: Kaggle run on `bigquery-public-data.chicago_crime.crime`, data from 2001-01-01 to 2026-10-20.

### Error per year (MAE, crimes per area per day)

| Test year | Baseline | Random Forest | GBT | Best model | Best improvement vs. baseline |
|---|---|---|---|---|---|
| 2019 | 3.4141 | 2.5037 | 2.4844 | GBT | 27.23% |
| 2020 | 3.1995 | 2.3643 | 2.3434 | GBT | 26.76% |
| 2021 | 3.0724 | 2.2468 | 2.2376 | GBT | 27.17% |
| 2022 | 3.3678 | 2.4509 | 2.4481 | GBT | 27.31% |
| 2023 | 3.5534 | 2.5634 | 2.5660 | Random Forest | 27.86% |
| 2024 | 3.4507 | 2.5017 | 2.4970 | GBT | 27.64% |
| 2025 | 3.3186 | 2.4074 | 2.4001 | GBT | 27.68% |
| **Average** | **3.3395** | **2.4340** | **2.4252** | GBT | 27.38% |

### RMSE per year

| Test year | Baseline | Random Forest | GBT |
|---|---|---|---|
| 2019 | 4.9821 | 3.5803 | 3.5312 |
| 2020 | 5.4733 | 3.9892 | 3.9601 |
| 2021 | 4.5655 | 3.2648 | 3.2384 |
| 2022 | 5.0737 | 3.6119 | 3.5834 |
| 2023 | 5.0654 | 3.6035 | 3.5992 |
| 2024 | 4.8116 | 3.4568 | 3.4498 |
| 2025 | 4.6298 | 3.3315 | 3.3203 |

### Top-10 hotspot hit rate (%)

| Test year | Baseline | Random Forest | GBT |
|---|---|---|---|
| 2019 | 69.8 | 76.7 | 76.4 |
| 2020 | 62.1 | 71.0 | 70.6 |
| 2021 | 62.4 | 71.6 | 71.2 |
| 2022 | 67.0 | 74.6 | 74.5 |
| 2023 | 66.6 | 74.7 | 74.9 |
| 2024 | 67.1 | 76.2 | 76.0 |
| 2025 | 67.7 | 76.5 | 76.4 |
| **Average** | **66.1** | **74.5** | **74.3** |

### Training vs. test error (MAE)

| Test year | RF train | RF test | RF test/train | GBT train | GBT test | GBT test/train |
|---|---|---|---|---|---|---|
| 2019 | 2.2822 | 2.5037 | 1.0971 | 2.4507 | 2.4844 | 1.0137 |
| 2020 | 2.2602 | 2.3643 | 1.0461 | 2.4374 | 2.3434 | 0.9614 |
| 2021 | 2.2291 | 2.2468 | 1.0079 | 2.3957 | 2.2376 | 0.9340 |
| 2022 | 2.1702 | 2.4509 | 1.1294 | 2.3351 | 2.4481 | 1.0484 |
| 2023 | 2.1586 | 2.5634 | 1.1875 | 2.3248 | 2.5660 | 1.1037 |
| 2024 | 2.1639 | 2.5017 | 1.1561 | 2.3396 | 2.4970 | 1.0673 |
| 2025 | 2.1644 | 2.4074 | 1.1123 | 2.3406 | 2.4001 | 1.0254 |

### Feature importance (2025, increase in MAE when the feature is shuffled)

| Feature | Random Forest | GBT |
|---|---|---|
| sum_30 | 1.4196 | 1.3295 |
| sum_90 | 0.7505 | 1.1727 |
| sum_7 | 0.1975 | 0.2557 |
| lag_1 | 0.0149 | 0.0284 |
| day_of_year | 0.0116 | 0.1797 |
| dow | 0.0108 | 0.0234 |
| month | 0.0024 | 0.1445 |
| all others | ≤ 0.0025 | ≤ 0.0050 |

The 30-day and 90-day totals carry almost everything. GBT also uses the season (`day_of_year`, `month`); Random Forest barely does. The six type-mix features, `trend_7_30`, `is_weekend` and `is_holiday` add almost nothing.

### Final model and 2026 demonstration

Random Forest trained on 2021–2025 (140,602 rows), predicting 2026-01-01 to 2026-08-31 (18,711 rows).

| Metric | Model | Baseline |
|---|---|---|
| MAE | 2.4141 | 3.2885 (improvement 26.6%) |
| RMSE | 3.4183 | 4.6862 |
| Top-10 hit rate | 75.5% | 67.4% |

Top predicted areas (crimes per day, predicted / actual): 25 (32.52 / 32.60), 8 (28.87 / 28.76), 28 (28.73 / 29.01), 43 (22.48 / 22.92), 32 (21.97 / 21.86).

### Data and cleaning (these must match exactly in Spark)

| Step | Rows removed | Rows left |
|---|---|---|
| Rows in the source | | 8,668,360 |
| 2. Keep October 2013 and later | 5,373,293 | 3,295,067 |
| 3. Remove records from 2026-09-01 on | 31,927 | 3,263,140 |
| 6. Empty date or community area | 2,725 | 3,260,415 |
| 7a. Community area not in 1–77 | 0 | 3,260,415 |
| 7b. Coordinates outside Chicago | 10 | 3,260,405 |
| 8. Duplicate case numbers (all homicide victim rows) | 378 | **3,260,027** |

- 48,341 clean rows have no coordinates (`has_geo = False`).
- Text fix: crime types 33 → 32 values; places 201 → 202 (empty values became "UNKNOWN").
- Daily table: 363,286 rows (77 areas × 4,718 days), 4.4% zero days, 8.97 crimes per area per day on average.
- Model table after the warm-up: 356,202 rows, 2014-01-01 to 2026-08-31.
- Each round: about 140,600 training rows and 28,105 test rows (28,182 in leap years).
- Only one month changes by more than 35%: May 2020 (+36.1%).

## Configuration

| Setting | Value |
|---|---|
| Data source | `bigquery-public-data.chicago_crime.crime` (Kaggle dataset `chicago/chicago-crime`, Internet on) |
| Expected end of data | 2026-10-20, tolerance 7 days |
| Warm-up | 2013-10-01 to 2013-12-31 |
| Modelling period | 2014-01-01 to 2026-08-31 |
| Cut-off | records from 2026-09-01 removed |
| Walk-forward | 7 rounds, test years 2019–2025, 5 training years each, gap 0 days |
| Final model | trained on 2021–2025, demonstration January–August 2026 |
| Chicago box | latitude 41.60 to 42.05, longitude −87.95 to −87.50 |
| Type-mix list | THEFT, BATTERY, CRIMINAL DAMAGE, NARCOTICS, ASSAULT, plus domestic share |
| COVID flag | 2020-03-01 to 2021-06-30 |
| Seed, top-k | 42, 10 |

18 features: `dow`, `month`, `day_of_year`, `is_weekend`, `is_holiday`, `lag_1`, `lag_7`, `sum_7`, `sum_30`, `sum_90`, `trend_7_30`, `share_theft`, `share_battery`, `share_criminal_damage`, `share_narcotics`, `share_assault`, `share_domestic`, `covid`.

Settings chosen by tuning (train 2014–2017, validate 2018, baseline MAE 3.4612):

| Model | Chosen settings | Validation MAE |
|---|---|---|
| Random Forest | 200 trees, max depth 14, min 10 rows per leaf, 50% of features per split | 2.5323 |
| GBT (`HistGradientBoostingRegressor`) | learning rate 0.03, 600 iterations, max depth 6, min 100 rows per leaf | 2.5050 |

The four settings tried for each model gave nearly the same validation MAE (2.532–2.536 for Random Forest, 2.505–2.516 for GBT).

## Notes

- **Corrections to the guide:** warm-up from October 2013, hour kept, target counts incidents (one per case number), 7-day gap optional, tuning on a validation year then retraining on all 5 years.
- **Run time on Kaggle:** the BigQuery download takes about 7 minutes (404 s); one Random Forest fit takes 25–45 s, one GBT fit 3–9 s.
- **The `covid` importance of 0.0000 proves nothing.** It is measured on 2025, where the flag is 0 on every row, so shuffling it cannot change anything.
- **Charts are not saved in this folder.** The MAE-per-year chart, the feature-importance chart and the others exist only in the Kaggle notebook output. Download them from there for the report.
- **Result files** are in `/kaggle/working`: `crimes_clean.parquet` (51.4 MB), `daily_predictions.csv`, `walkforward_predictions.csv`, `error_per_year.csv`, `cleaning_log.csv`. Download them; W3 and W5 need them.

## W3: the same pipeline in PySpark (local mode)

Notebook: `chicago_crime_hotspots_spark.ipynb`. It was run completely on Kaggle on 17 November 2026 (corrected on 27 December: this file said it had never run). Results: `data/kaggle_w3/`.

What it does, in the same order as W2:

- **Setup:** checks Java (installs Java 17 if needed), installs PySpark 4.0.1 if missing, starts a session in `local[*]` with about 60% of the memory for the driver.
- **Load:** the BigQuery table is downloaded once to a Parquet file with the W2 queries, then read by Spark. A CSV path is read by Spark directly.
- **Cleaning, exploration, daily counts, features:** Spark SQL (`filter`, `groupBy`, `crossJoin`, windows with `lag` and `rowsBetween`).
- **Models:** `RandomForestRegressor` and `GBTRegressor` from Spark MLlib, same grids, same tuning year, same 7 rounds.
- **Evaluation:** same tables and charts, plus section 10.6, which compares the Spark results with the W2 reference numbers above.

How to run it:

1. Turn Internet on in the Kaggle notebook settings and keep `chicago/chicago-crime` attached.
2. First run with `QUICK_TEST = True` (the default): 2 rounds, 20 trees, no tuning. It is only there to find errors; its model scores mean nothing.
3. Then set `QUICK_TEST = False` and use *Save Version → Save & Run All*. The run time of the full run is unknown; GBT with 600 iterations is expected to be the slow part. `RUN_TUNING = False` skips the tuning and reuses the W2 settings.

What must match W2:

- **Exactly:** the cleaning counts, the model table size (356,202 rows) and the baseline MAE per year.
- **Closely (1–2%):** Random Forest and GBT errors. Spark builds trees on 64 bins and has no leaf limit for boosted trees, so the scores cannot be identical.

Open points:

- The date gate stops the run if the BigQuery table no longer ends within 7 days of 20 October 2026.
- Result files are written with the prefix `spark_`, so they do not replace the W2 files.
- **Final model is saved (added 2026-12-03).** Part 11 saves it right after training to `spark_final_model/` and `spark_final_model.zip` in `/kaggle/working`, with a `model_info.json`. Before this the model was only in memory and was lost when the Kaggle session restarted after the first long run.
- **`RUN_WALKFORWARD = False`** skips parts 9 and 10 and trains `MODEL_IF_SKIPPED` (default `"rf"`, the W2 winner) as the final model. Use it with `RUN_TUNING = False` to get the model back quickly. The walk-forward, error-per-year and week 2 comparison files are not written in that mode.

## Web app: forecasting with the Spark model (added 3 December 2026)

Folder: `app/` (see `app/README.md`). It uses `spark_final_model.zip` (the Random Forest saved in part 11) to forecast crimes per community area.

- **Backend + API:** FastAPI, `app/backend/`. Start it with `cd app/backend && .venv/bin/uvicorn main:app --port 8765`, then open http://localhost:8765 (API docs at `/docs`).
- **Model without Spark:** the 200 trees are read straight from the model's Parquet files and run with numpy. No Java or PySpark is needed. It loads in about 3 s, and predicting the 77 areas takes a few ms. A test checks it against an independent slow tree-by-tree reading (identical output).
- **Data:** live from the City of Chicago open data portal (dataset `ijzp-q8t2`, the same data as the BigQuery table): the last 200 days of daily counts per area, refreshed every 6 hours, cached on disk.
- **Features:** the same 18 as notebook cell 45.
- **Frontend:** plain HTML/JS. A map of the 77 areas (predicted / actual / error), the top-10 hotspot list, a 90-day chart per area (actual against one-day-ahead predictions), "today and next 7 days", and a what-if form.
- **Two cleaning steps are not done** (the portal query is aggregated): duplicate case numbers (~0.01% of rows) and coordinates outside the Chicago box (10 rows in 3.2 M).

### Check on new data (never seen by the model)

Backtest on 2026-08-15 to 2026-11-23 (101 days × 77 areas), next-day predictions:

| Metric | Model | Baseline (same day last week) | Reference, Jan–Aug 2026 (model / baseline) |
|---|---|---|---|
| MAE | 2.39 | 3.23 (improvement 26.0%) | 2.41 / 3.29 |
| RMSE | 3.27 | 4.47 | 3.42 / 4.69 |
| Top-10 hit rate | 74.9% | 66.4% | 75.5% / 67.4% |

The model keeps its accuracy on autumn 2026, after the end of the demonstration period.

### Forecast for today and the next week (made 3 December 2026)

**Important:** the portal publishes crimes with a delay of about a week. On 3 December the latest complete day is **2026-11-23**. The only true next-day forecast is for 2026-11-24 (590 crimes, whole city). Today and the next week are **projections**, built step by step: each predicted day is used as history for the next one. "Days ahead" counts from the latest data. These numbers follow the recent level and the weekday pattern; they cannot see day-to-day surprises, so they are less reliable than the 2.39 MAE above.

**Today, 2026-12-03 (Thursday), 10 days ahead: 586 crimes predicted in the whole city.**

| Rank | Area | Name | Predicted crimes | Same day last week (projected) |
|---|---|---|---|---|
| 1 | 25 | Austin | 30.5 | 30 |
| 2 | 8 | Near North Side | 24.4 | 23 |
| 3 | 28 | Near West Side | 24.4 | 22 |
| 4 | 43 | South Shore | 20.9 | 20 |
| 5 | 32 | Loop | 20.5 | 21 |
| 6 | 23 | Humboldt Park | 15.9 | 16 |
| 7 | 24 | West Town | 15.8 | 16 |
| 8 | 69 | Greater Grand Crossing | 15.7 | 16 |
| 9 | 71 | Auburn Gresham | 15.6 | 17 |
| 10 | 49 | Roseland | 15.2 | 15 |

**Today and the next 7 days:**

| Date | Days ahead | Whole city | Top 5 areas (predicted crimes) |
|---|---|---|---|
| 2026-12-03 (Thursday) | 10 | 586 | 25 Austin (30.5), 8 Near North Side (24.4), 28 Near West Side (24.4), 43 South Shore (20.9), 32 Loop (20.5) |
| 2026-12-04 (Friday) | 11 | 593 | 25 Austin (30.5), 8 Near North Side (29.5), 28 Near West Side (25.4), 43 South Shore (21.0), 32 Loop (20.4) |
| 2026-12-05 (Saturday) | 12 | 594 | 8 Near North Side (34.4), 25 Austin (30.2), 28 Near West Side (26.0), 43 South Shore (20.8), 32 Loop (20.8) |
| 2026-12-06 (Sunday) | 13 | 592 | 8 Near North Side (33.9), 25 Austin (29.6), 28 Near West Side (27.1), 32 Loop (20.5), 43 South Shore (20.4) |
| 2026-12-07 (Monday) | 14 | 586 | 25 Austin (30.3), 28 Near West Side (25.3), 8 Near North Side (24.3), 43 South Shore (21.1), 32 Loop (20.3) |
| 2026-12-08 (Tuesday) | 15 | 581 | 25 Austin (30.1), 28 Near West Side (24.0), 8 Near North Side (23.7), 43 South Shore (21.0), 32 Loop (20.4) |
| 2026-12-09 (Wednesday) | 16 | 583 | 25 Austin (30.5), 28 Near West Side (23.9), 8 Near North Side (23.8), 43 South Shore (21.1), 32 Loop (20.5) |
| 2026-12-10 (Thursday) | 17 | 584 | 25 Austin (30.9), 8 Near North Side (24.1), 28 Near West Side (23.9), 43 South Shore (21.1), 32 Loop (20.4) |

- The whole city stays between about 580 and 595 crimes per day.
- The same five areas lead every day: Austin (25), Near North Side (8), Near West Side (28), South Shore (43), Loop (32).
- Near North Side rises to about 34 on Saturday and Sunday (5–6 December) and becomes the first hotspot at the weekend. The other days it is about 24.
- Updated numbers: the "Today and next 7 days" panel in the app, or `GET /api/forecast/multi?days=8`. Once the portal adds newer days (after a refresh), the projection gets shorter and more reliable.
