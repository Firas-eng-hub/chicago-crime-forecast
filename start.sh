#!/usr/bin/env bash
# Starts everything: Elasticsearch + Kibana + Filebeat (Docker), the worker and the app. Ctrl+C stops the app and the worker.
# "docker compose -f infra/docker-compose.yml stop" stops the Docker part; the data is kept.
set -euo pipefail
cd "$(dirname "$0")"
PY="$PWD/app/backend/.venv/bin/python"
mkdir -p app/backend/logs
"$PY" infra/setup.py secrets
docker compose -f infra/docker-compose.yml up -d --wait elasticsearch
docker compose -f infra/docker-compose.yml up -d
"$PY" pipeline/worker.py &
trap 'kill %1 2>/dev/null' EXIT
echo "App:    http://localhost:8765     accounts: app/backend/data/demo_accounts.json"
echo "Kibana: http://localhost:5601     passwords: infra/.env (our team: user elastic; limited read-only demo: user customer)"
cd app/backend && "$PY" -m uvicorn main:app --port 8765 --no-access-log
