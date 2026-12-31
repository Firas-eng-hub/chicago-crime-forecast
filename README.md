# Chicago Crime Hotspot Forecasting

Forecasts the number of reported crimes per day in each of Chicago's 77 community areas, up to 45 days after the latest data.

**Live: https://chicago-crime-forecast.vercel.app** (no account needed)

**Launch video (57 s):** [watch or download](https://github.com/Firas-eng-hub/chicago-crime-forecast/releases/tag/launch-video)

![The app](docs/screenshots/19-ui-past-days.png)

- **Model:** Spark MLlib Random Forest, 200 trees, 18 features. Average error: 2.41 crimes per area and day on January to August 2026, against 3.29 for "same day last week".
- **Data:** [Crimes - 2001 to Present](https://data.cityofchicago.org/Public-Safety/Crimes-2001-to-Present/ijzp-q8t2), City of Chicago, 7 to 10 days late.
- **Retraining:** the accuracy is checked when new data arrives. A person approves the training, then decides whether the new model is used.

## Who uses what

| | For | Used to |
|---|---|---|
| Website | the customer: this is the product | see the forecast on the map, by day and by area |
| Administration page | an administrator of our team | approve a training, choose the model |
| Kibana | our team: internal tool | see what customers use, watch the model, analyse crimes |

## Two ways to run it

| | Online | On one machine |
|---|---|---|
| Website | Vercel | `uvicorn`, port 8765 |
| Database | Postgres (Neon) | SQLite file |
| Data, accuracy check, retraining | GitHub Actions, every hour ([online.yml](.github/workflows/online.yml)) | `pipeline/worker.py` |
| Spark training | private Kaggle notebook | private Kaggle notebook |
| Elasticsearch and Kibana | not used | Docker (`infra/`) |
| Access | public, administration with an account | every page needs an account |

```bash
cd app/backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python manage.py demo && cd ../..
./start.sh        # app: http://localhost:8765   Kibana: http://localhost:5601
```
The repository holds the model as one compact file (`app/model/forest.npz`). The original Spark folder is too heavy for it.
Loading Elasticsearch with single crimes also needs `crimes_clean.parquet`, an output of the week 2 notebook.

## Folders

| | |
|---|---|
| `chicago_crime_hotspots.ipynb`, `chicago_crime_hotspots_spark.ipynb` | cleaning, features and models: scikit-learn, then Spark |
| `app/` | the website: FastAPI and plain JavaScript ([README](app/README.md)) |
| `pipeline/` | data download, accuracy check, retraining, Elasticsearch loading |
| `infra/` | Elasticsearch, Kibana, Filebeat, dashboards |
| `docs/` | [steps](docs/progress.md), [decisions](docs/decisions.md), screenshots, test outputs |

## Use with care
The forecast is built on **reported** crime. Areas with more police presence record more crimes, so it is an analysis tool, not a patrol order, and it says nothing about a person or an address.
