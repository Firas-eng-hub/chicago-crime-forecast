# Progress log: logging, Elasticsearch, Kibana, retraining and the new app

Work done on **27 December 2026**. Each step says what was done, how, the result and the evidence.
The reasons are in [decisions.md](decisions.md). Weeks 2 and 3 are in [../progress.md](../progress.md).

| Step | Subject | Status |
|---|---|---|
| 0 | Starting point | Done |
| 1 | Data: Kaggle files and portal | Done |
| 2 | App: accounts, logs, usage, saved forecasts, 45 days | Done |
| 3 | Elasticsearch, Kibana, Filebeat (W5) | Done |
| 4 | Loading the data (W5) | Done, counts match |
| 5 | Kibana dashboards (W7) | Done |
| 6 | Retraining with approval | Done, **your decision on the new model is open** |
| 7 | New design of the app | Done |
| 8 | Tests and proof | Done, 29 tests pass |
| 9 | Report | Done, French, PDF and LaTeX |
| – | Spark (W4) and Elasticsearch (W6) on several machines | **Not done**: one machine |

## Step 0. Starting point
- **What:** a copy of the original files was kept, and the app was photographed before any change.
- **Evidence:**

![The app before the changes](screenshots/00-app-before.png)

## Step 1. Data
- **What:** the result files of the week 2 notebook and the week 3 Spark notebook were downloaded from Kaggle with your token. The token is only in `.env`, readable by you alone.
- **How:** `data/kaggle_w2/` and `data/kaggle_w3/`; newer crimes with `pipeline/fetch_crimes.py --since 2026-09-01`.
- **Result:** 3,260,027 clean crimes until 31 August 2026, plus 67,548 portal rows. After the same cleaning steps, 67,406 were left (137 without a valid area, 5 duplicates).
- **Found on the way:** the Spark notebook **had** already been run completely on 17 November. Its Random Forest errors differ from week 2 by at most 0.25%. The main progress file said "not run yet"; this is corrected.

## Step 2. App
- **What:** login with organization and role, JSON logs, usage events, saved forecasts, 45-day limit, administration page.
- **How:** new files `auth.py`, `store.py`, `logs.py`, `manage.py` in `app/backend/`; new routes in `main.py`.
- **Details:** passwords are hashed (scrypt), five wrong passwords lock a name for 15 minutes, every data route needs a login. Each new data date saves 3,465 predictions (77 areas × 45 days), and a saved forecast is never rewritten.

![Login page](screenshots/01-login.png)

## Step 3. Elasticsearch, Kibana, Filebeat
- **What:** three containers, version 9.3.2, reachable only from this machine, with passwords and memory limits.
- **How:** `infra/docker-compose.yml`, `infra/filebeat.yml`, `infra/setup.py` (indexes, roles, 30 days of logs).
- **Problems solved:**
  - The disk was 87% full, and Elasticsearch stops placing data at 85 to 90% by default. Fixed limits in gigabytes are used instead.
  - Filebeat ignored log files smaller than 1,024 bytes, so the first events did not arrive. The limit is now 64 bytes.

## Step 4. Loading the data
- **How:** `pipeline/load_es.py`. Fixed document numbers, so loading twice creates no duplicates.

| Index | Documents | Content |
|---|---|---|
| `cc-crimes` | 3,327,433 | one per crime, October 2013 to December 2026 |
| `cc-predictions` | 192,423 | next-day predictions for 2026, forecasts replayed every Monday, forecasts saved by the app |
| `cc-model-metrics` | 1,053 | daily error of the model and two simple rules |
| `cc-error-per-year` | 42 | weeks 2 and 3, years 2019 to 2025 |
| `cc-areas` | 77 | boundaries for the map |

- **Checks:** crimes until 31 August 2026: **3,260,027, exactly the number of week 2**. Error for January to August 2026: 2.4169 (week 2: 2.4141); baseline 3.2885 (3.2885).

## Step 5. Kibana dashboards
- **How:** `infra/dashboards.py` builds them from code; copies are in `infra/kibana/`.
- **Problems solved:** Kibana refused the first import because no format version was given. The heatmap sorted hours as text (0, 1, 10, 11), so a two-digit hour field was added.

**Customer dashboard** (read-only account): map, actual against predicted, error per area, hour × weekday, error per year.

![Customer dashboard](screenshots/06-kibana-customer.png)

**Usage dashboard** (our team, refreshes every 10 seconds). Almost all the activity shown is test traffic, marked `synthetic: true`.

![Usage dashboard](screenshots/07-kibana-usage.png)

**Model health dashboard** (our team).

![Model health dashboard](screenshots/08-kibana-model-health.png)

## Step 6. Retraining with approval
- **How:** `pipeline/worker.py` checks the accuracy when new data arrives and trains only after approval (`pipeline/train.py`, Spark on Kaggle).
- **What was run:** a request was made on the administration page and approved with the demo administrator account, to test the whole path. Spark trained on 140,602 rows (28 October 2021 to 27 October 2026). The Kaggle run took about 6 minutes.

![Request waiting for approval (first design)](screenshots/05-admin-waiting-approval.png)

| 51 days nobody trained on (28 Oct to 17 Dec 2026) | MAE | RMSE | Top-10 found |
|---|---|---|---|
| New model | 2.2790 | 3.0839 | 74.7% |
| Model in use | 2.2834 | 3.0967 | 74.5% |
| 28-day average | 2.3338 | 3.1825 | 72.9% |
| Same day last week | 3.0889 | 4.2287 | 65.9% |

- **Result:** the new model is 0.19% better, which is practically the same. **The old model is still in use. The final choice is yours**, on the administration page.
- **Open question of week 3 solved:** Spark's own predictions for 500 rows were compared with the app's reader. The largest difference is 0.00000000000002.
- **Evidence:** [worker log](evidence/worker-retraining-log.txt) (it still shows the first wording, "use the new model", corrected afterwards: decision 14) and:

![New model waiting for a decision](screenshots/09-admin-trained-waiting.png)

## Step 7. New design of the app
- **What:** a 3D night map, a time-lapse of the coming month, a view per area, and past days with the error per area. It also works on a phone.
- **How:** `app/frontend/`, with MapLibre for the 3D map.

![The city today](screenshots/02-app.png)

![One area](screenshots/03-app-area.png)

![Time-lapse while playing](screenshots/03b-app-timelapse.png)

![A past day: predicted minus actual](screenshots/03c-app-past-error.png)

![On a phone](screenshots/03d-app-phone.png)

## Step 8. Tests and proof

| Test | Result | Evidence |
|---|---|---|
| Automatic tests of the app and the pipeline | 23 + 6 passed | [tests.txt](evidence/tests.txt) |
| The customer account reads crimes but not usage, logs or model data, and cannot delete | all as expected | [customer-access.txt](evidence/customer-access.txt) |
| Elasticsearch stopped, 20 events sent | the app kept working, all 20 arrived later | [elasticsearch-outage.txt](evidence/elasticsearch-outage.txt) |
| Alert, on a copy, with the limit lowered to 2.20 on purpose | alert shown, one request created, no second one | [alert-test.txt](evidence/alert-test.txt) |
| Forecast against reality on 17 December 2026 (replayed) | 555 predicted, 513 reported, error 2.28 per area, 8 of the top 10 right | [day-2026-12-17.txt](evidence/day-2026-12-17.txt) |
| Switch to the new model and back, on a copy | both worked, the forecast returned to the same value | [model-switch-and-rollback.txt](evidence/model-switch-and-rollback.txt) |

![Alert test on a copy, with a lowered limit](screenshots/10-admin-alert-test.png)

## Step 9. Report
- **What:** [Rapport_Chicago_Crime.pdf](../report/Rapport_Chicago_Crime.pdf), in French, on the model of the microservices report.
- **How:** LaTeX in `report/latex/`, compiled here with Tectonic 0.17.0 (kept outside the project). `report/chicago-crime-rapport-latex.zip` can be uploaded to Overleaf; that was not tested.

## What is not done
- **Week 4 (Spark on several machines):** not started.
- **Week 6 (several machines):** skipped by your choice. Check that your teacher accepts it.
- **Real customers:** all organizations are demo names, and most usage is simulated.
- **Saved forecasts against reality:** the first saved forecast is from 27 December 2026, so its real counts will only appear when the portal publishes them. Until then, accuracy by days ahead comes from replayed forecasts.
- **Online use:** everything runs on this machine without HTTPS. Selling it needs a server, HTTPS, backups and a legal check of the police use case.

## How to run it
```bash
./start.sh        # app: http://localhost:8765   Kibana: http://localhost:5601
app/backend/.venv/bin/python tools/demo_traffic.py 5     # 5 minutes of marked test traffic
```
App passwords: `app/backend/data/demo_accounts.json`. Kibana passwords: `infra/.env`.

**Demo in five minutes:** sign in as `analyst`, press play, open Austin, choose 12 December and *Error*. Start the test traffic and show the usage dashboard moving. Sign in as `admin` and show the open decision.
