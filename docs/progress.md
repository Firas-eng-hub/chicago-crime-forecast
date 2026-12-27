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
| 8 | Tests and proof | Done, 36 tests pass |
| 9 | Report | Done, French, PDF and LaTeX (not in the repository) |
| 10 | GitHub and the public website | Done, **https://chicago-crime-forecast.vercel.app** |
| 11 | Website: unusual areas, my areas, busy hours | Done |
| 12 | Website: easier to understand and use | Done |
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
- **What:** three dashboards for our team. Kibana is an internal tool; the customer's product is the website (decision 7).
- **How:** `infra/dashboards.py` builds them from code; copies are in `infra/kibana/`.
- **Problems solved:** Kibana refused the first import because no format version was given. The heatmap sorted hours as text (0, 1, 10, 11), so a two-digit hour field was added.

**Crime dashboard**, opened with a separate read-only account to demonstrate access rights: map, actual against predicted, error per area, hour × weekday, error per year.

![Crime dashboard](screenshots/06-kibana-customer.png)

**Usage dashboard** (refreshes every 10 seconds). Almost all the activity shown is test traffic, marked `synthetic: true`.

![Usage dashboard](screenshots/07-kibana-usage.png)

**Model health dashboard.**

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
| Automatic tests of the app and the pipeline | 27 + 6 passed, and 3 for the online mode | [tests.txt](evidence/tests.txt) |
| The limited Kibana account (`customer`) reads crimes but not usage, logs or model data, and cannot delete | all as expected | [customer-access.txt](evidence/customer-access.txt) |
| Elasticsearch stopped, 20 events sent | the app kept working, all 20 arrived later | [elasticsearch-outage.txt](evidence/elasticsearch-outage.txt) |
| Alert, on a copy, with the limit lowered to 2.20 on purpose | alert shown, one request created, no second one | [alert-test.txt](evidence/alert-test.txt) |
| Forecast against reality on 17 December 2026 (replayed) | 555 predicted, 513 reported, error 2.28 per area, 8 of the top 10 right | [day-2026-12-17.txt](evidence/day-2026-12-17.txt) |
| Switch to the new model and back, on a copy | both worked, the forecast returned to the same value | [model-switch-and-rollback.txt](evidence/model-switch-and-rollback.txt) |

![Alert test on a copy, with a lowered limit](screenshots/10-admin-alert-test.png)

## Step 9. Report
- **What:** `report/Rapport_Chicago_Crime.pdf` (only on this machine), in French, on the model of the microservices report.
- **How:** LaTeX in `report/latex/`, compiled here with Tectonic 0.17.0 (kept outside the project). `report/chicago-crime-rapport-latex.zip` can be uploaded to Overleaf; that was not tested.

## Step 10. GitHub and the public website
- **What:** the project is on GitHub (public, without the report) and the website is on Vercel. Anyone can open it. Administration still needs an account.
- **How:**
  1. The app now runs on two databases: SQLite here, Postgres (Neon, free plan) online. The code is the same (`app/backend/store.py`).
  2. The Spark model was copied to one 12.7 MB file, `app/model/forest.npz`. Every tree value is identical to the Spark files (a test checks it).
  3. GitHub Actions replaces the local worker: `.github/workflows/online.yml` starts every hour and runs `pipeline/online.py` when there is work.
  4. Spark training still runs on Kaggle, in a second private notebook, so the local and the online training never collide.
- **Result:** the website gives the same forecast as the local app (561.6 crimes for 18 December).
- **Retraining tested online, from start to finish:** request and approval on the website, training on 140,602 rows (396 s on Kaggle), comparison, model saved. The result is the same as in step 6: 0.19% better, so no need to switch. **The old model is still in use online. The decision is yours**, on the online administration page.
- **Checked before publishing:** 20 passwords, keys and addresses were searched in all files of the repository. None was found.
- **Evidence:** [access without an account](evidence/online-access.txt), [online training log](evidence/online-retraining-log.txt) and:

![The public website](screenshots/11-online-visitor.png)

![Retraining request online](screenshots/12-online-request.png)

![New model waiting for a decision, online](screenshots/13-online-trained.png)

![The website on a phone](screenshots/14-online-phone.png)

## Step 11. Website: unusual areas, my areas, busy hours
- **Unusual:** each area is compared with its usual level, the average of the crimes really reported over 28 days. A new map view shows areas above usual in amber and below in blue, and lists the ten furthest from usual.
- **My areas:** search among the 77 areas and press the star to keep one at the top. The choice stays in the browser, so no account is needed.
- **Busy hours:** in each area, the share of reported crimes per hour, for weekdays or weekends depending on the chosen day. Source: 365 days of the city portal, downloaded again every week (`app/backend/hours.py`). When an area has fewer than 400 crimes for that kind of day, all days are used together.
- **Not built:** a range around each prediction, because the model does not give one (decision 22).
- **How far to trust "unusual":** checked on 23 starting dates of 2026, up to 45 days ahead. When the model expected at least 2 crimes above usual, the real number was above usual in 59% of the cases; for 2 below, 77%. The page calls it a hint.

![Areas above and below usual](screenshots/15-app-unusual.png)

![One area with its busy hours](screenshots/16-app-hours.png)

![My areas on a phone](screenshots/17-app-my-areas-phone.png)

## Step 12. Website: easier to understand and use
- **Starting point:** "Actual" and "Error" were greyed out on future days and nothing said why. Past days could only be reached with a small date field.
- **What changed:**
  1. Buttons that cannot work are hidden instead of greyed out.
  2. A **Past days / Coming days** switch. Past days show what was expected and what was reported, day by day and week by week. Choosing a date also moves the strip to that date.
  3. Clear names: *Expected*, *Compared with usual*, *Really reported*, *Model error*, with one line that explains the active view.
  4. Side panel: headline, ten areas to watch, then My areas. As soon as an area is saved, My areas moves above the ten areas.
  5. Three tips on the first visit. They can be closed, do not come back, and can be opened again at the bottom of the panel.
  6. Bigger days, month names, and a line where a new month starts.
- **Also fixed:** a slow answer for an earlier date can no longer replace the date chosen last.
- **Checked:** desktop at 1024, 1280, 1440 and 1920 pixels wide, and a phone, without errors.

![First visit](screenshots/18-ui-first-visit.png)

![Past days with the model error](screenshots/19-ui-past-days.png)

![Past days on a phone](screenshots/20-ui-phone.png)

## What is not done
- **Week 4 (Spark on several machines):** not started.
- **Week 6 (several machines):** skipped by your choice. Check that your teacher accepts it.
- **Real customers:** all organizations are demo names, and most usage is simulated.
- **Saved forecasts against reality:** the first saved forecast is from 27 December 2026, so its real counts will only appear when the portal publishes them. Until then, accuracy by days ahead comes from replayed forecasts.
- **Elasticsearch and Kibana online:** they stay on this machine (decision 18). The usage of the public website is therefore not in the dashboards.
- **Selling it:** the website is a demo on free plans. A real customer needs guaranteed service, tested backups and a legal check of the police use case.

## How to run it
```bash
./start.sh        # app: http://localhost:8765   Kibana: http://localhost:5601
app/backend/.venv/bin/python tools/demo_traffic.py 5     # 5 minutes of marked test traffic
```
Online: https://chicago-crime-forecast.vercel.app, administrator account in `.env.online` (only on this machine). New version of the website: push to `main`, Vercel publishes it by itself.
Local app passwords: `app/backend/data/demo_accounts.json`. Kibana passwords: `infra/.env`.

**Demo in five minutes:** sign in as `analyst`, press play, open Austin, choose 12 December and *Error*. Start the test traffic and show the usage dashboard moving. Sign in as `admin` and show the open decision.
