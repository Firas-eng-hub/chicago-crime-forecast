"""Prepares Elasticsearch: secrets, index mappings, 30-day log retention, roles and users. Safe to run again.

  python infra/setup.py secrets        creates infra/.env with random passwords (kept if it exists)
  python infra/setup.py elasticsearch  after "docker compose up -d elasticsearch"
"""
import os
import secrets
import sys
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(HERE, ".env")
NAMES = ["ELASTIC_PASSWORD", "KIBANA_PASSWORD", "FILEBEAT_PASSWORD", "LOADER_PASSWORD", "CUSTOMER_PASSWORD",
         "KIBANA_KEY_1", "KIBANA_KEY_2", "KIBANA_KEY_3"]
ES = "http://127.0.0.1:9200"


def env() -> dict:
    with open(ENV) as f:
        return dict(line.strip().split("=", 1) for line in f if "=" in line and not line.startswith("#"))


def make_secrets():
    if os.path.exists(ENV):
        print("infra/.env already exists, kept")
        return
    fd = os.open(ENV, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("# Random passwords of the local Elasticsearch stack. Never commit this file.\n")
        f.writelines(f"{n}={secrets.token_hex(20)}\n" for n in NAMES)
    print("created infra/.env")


KW, INT, FLOAT, BOOL, DATE = ({"type": t} for t in ("keyword", "integer", "float", "boolean", "date"))
DAY = {"type": "date", "format": "yyyy-MM-dd"}
AREA = {"area": {"type": "short"}, "area_name": KW}

INDEXES = {
    # one document per crime (id = case number)
    "cc-crimes": {"date": DATE, "hour": {"type": "byte"}, "weekday": KW, "weekday_no": {"type": "byte"}, "year": {"type": "short"}, **AREA,
                  "primary_type": KW, "location_description": KW, "arrest": BOOL, "domestic": BOOL, "location": {"type": "geo_point"},
                  "source": KW},
    # one document per model, data date, target day and area
    "cc-predictions": {"date": DAY, "origin": DAY, "days_ahead": INT, "horizon": KW, **AREA, "model_version": KW, "kind": KW,
                       "predicted": FLOAT, "actual": FLOAT, "error": FLOAT, "abs_error": FLOAT, "lastweek": FLOAT, "abs_error_lastweek": FLOAT,
                       "mean28": FLOAT, "abs_error_mean28": FLOAT, "hotspot": BOOL, "actual_hotspot": BOOL, "hotspot_hit": FLOAT, "made_at": DATE},
    # daily accuracy of the active model, and the 28-day check behind the alert
    "cc-model-metrics": {"date": DAY, "model_version": KW, "rule": KW, "mae": FLOAT, "mae_28d": FLOAT, "rmse": FLOAT, "top10_hit_rate": FLOAT,
                         "limit": FLOAT, "data_age_days": INT, "checked_at": DATE},
    # error per test year of the notebooks (weeks 2 and 3)
    "cc-error-per-year": {"test_year": KW, "model": KW, "run": KW, "mae": FLOAT, "rmse": FLOAT, "train_mae": FLOAT, "hit_rate": FLOAT},
    # boundaries of the 77 areas, for the map
    "cc-areas": {"area_key": KW, **AREA, "boundary": {"type": "geo_shape"}},
}
COMMON_LOG = {"@timestamp": DATE, "account_id": KW, "org": KW, "role": KW, "session": KW, "synthetic": BOOL}
STREAMS = {
    "cc-applog": {**COMMON_LOG, "kind": KW, "level": KW, "method": KW, "route": KW, "status": {"type": "short"}, "duration_ms": FLOAT,
                  "error": {"type": "text", "fields": {"keyword": {"type": "keyword", "ignore_above": 300}}}, "trace": {"type": "text", "index": False},
                  "action": KW, "model_version": KW, "latest_data": DAY, "data_age_days": INT},
    "cc-usage": {**COMMON_LOG, "event": KW, "area": {"type": "short"}, "area_name": KW, "chosen_date": DAY, "days_from_today": INT, "value": KW},
}


def elasticsearch():
    e = env()
    es = httpx.Client(base_url=ES, auth=("elastic", e["ELASTIC_PASSWORD"]), timeout=60)
    for _ in range(60):
        try:
            if es.get("/").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(3)

    def call(method, path, body=None):
        r = es.request(method, path, json=body)
        if r.status_code >= 300:
            sys.exit(f"{method} {path}: {r.status_code} {r.text[:500]}")
        return r.json()

    for name, props in INDEXES.items():
        if es.head(f"/{name}").status_code == 404:
            call("PUT", f"/{name}", {"settings": {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "5s"},
                                     "mappings": {"dynamic": "strict", "properties": props}})
            print("index", name)
    # Two-digit hour ("00" to "23"), so that Kibana's heatmap sorts the hours correctly
    call("PUT", "/cc-crimes/_mapping", {"runtime": {"hour_label": {"type": "keyword", "script": {"source": "long h = doc['hour'].value; emit(h < 10 ? '0' + h : '' + h)"}}}})
    for name, props in STREAMS.items():
        call("PUT", f"/_index_template/{name}", {
            "index_patterns": [name], "data_stream": {}, "priority": 500,
            "template": {"settings": {"number_of_replicas": 0, "refresh_interval": "2s"}, "lifecycle": {"data_retention": "30d"},
                         "mappings": {"dynamic": True, "properties": props}}})
        if es.get(f"/_data_stream/{name}").status_code == 404:
            call("PUT", f"/_data_stream/{name}")
        print("data stream", name, "(kept 30 days)")

    call("POST", "/_security/user/kibana_system/_password", {"password": e["KIBANA_PASSWORD"]})
    call("PUT", "/_security/role/cc_filebeat", {"cluster": ["monitor"], "indices": [{"names": list(STREAMS), "privileges": ["create_doc", "auto_configure", "view_index_metadata"]}]})
    call("PUT", "/_security/role/cc_loader", {"cluster": ["monitor"], "indices": [{"names": list(INDEXES), "privileges": ["read", "write", "maintenance", "view_index_metadata", "manage"]}]})
    # The role cc_customer also needs Kibana rights, so infra/dashboards.py creates it
    for user, password, role in (("cc_filebeat", "FILEBEAT_PASSWORD", "cc_filebeat"), ("cc_loader", "LOADER_PASSWORD", "cc_loader"),
                                 ("customer", "CUSTOMER_PASSWORD", "cc_customer")):
        call("PUT", f"/_security/user/{user}", {"password": e[password], "roles": [role]})
    print("users: cc_filebeat, cc_loader, customer (read-only)")


if __name__ == "__main__":
    {"secrets": make_secrets, "elasticsearch": elasticsearch}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
