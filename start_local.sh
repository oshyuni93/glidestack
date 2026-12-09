#!/usr/bin/env bash
set -e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="/home/ubuntu/venv/bin/python3"
UVICORN_BIN="/home/ubuntu/venv/bin/uvicorn"

echo "=== Building Vue.js 3 Web UI ==="
cd "$ROOT_DIR/frontend"
if [ ! -e node_modules ] && [ -d /home/ubuntu/actionscript/OntologyDashboard/node_modules ]; then
  ln -sfn /home/ubuntu/actionscript/OntologyDashboard/node_modules ./node_modules
fi
./node_modules/.bin/vite build

echo "=== Starting P2V Migration Platform Control Plane & Worker (Port 8000) ==="
cd "$ROOT_DIR/backend"
PYTHONPATH=. "$UVICORN_BIN" app.main:app --host 0.0.0.0 --port 8000

