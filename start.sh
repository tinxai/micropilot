#!/usr/bin/env bash
# One-command local startup: creates a venv, installs deps, builds the UI (if needed) and serves everything on :8000.
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8000}"

PY="${PYTHON:-}"
if [ -z "$PY" ]; then for c in python3.12 python3.11 python3.13 python3; do command -v "$c" >/dev/null 2>&1 && PY="$c" && break; done; fi
echo "▸ Using $($PY --version)"

if [ ! -d backend/.venv ]; then
  echo "▸ Creating virtualenv + installing backend dependencies…"
  if command -v uv >/dev/null 2>&1; then uv venv --python "$PY" backend/.venv >/dev/null && uv pip install --python backend/.venv/bin/python -r backend/requirements.txt
  else "$PY" -m venv backend/.venv && backend/.venv/bin/pip install -q -r backend/requirements.txt; fi
fi

if [ ! -d frontend/node_modules ]; then echo "▸ Installing frontend dependencies…"; (cd frontend && npm install --no-audit --no-fund); fi
if [ ! -d frontend/dist ] || [ -n "$(find frontend/src -newer frontend/dist/index.html -type f 2>/dev/null | head -1)" ]; then
  echo "▸ Building frontend…"; (cd frontend && npm run build >/dev/null)
fi

[ -f .env ] && set -a && . ./.env && set +a
mkdir -p data
echo "▸ MicroPilot → http://localhost:$PORT   (deterministic demo mode unless OPENROUTER_API_KEY is set)"
cd backend
exec .venv/bin/python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port "$PORT"
