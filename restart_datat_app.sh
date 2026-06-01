#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/root/chatbot/db_chatbot/datat_chatbot"
BACKEND_LOG="run_logs/backend_8010.log"
FRONTEND_LOG="run_logs/frontend_8510.log"
BACKEND_PID="run_logs/backend_8010.pid"
FRONTEND_PID="run_logs/frontend_8510.pid"
BACKEND_PORT="8010"
FRONTEND_PORT="8510"

cd "$APP_DIR"
mkdir -p run_logs

kill_port_listener() {
  local port="$1"
  if command -v fuser >/dev/null 2>&1; then
    fuser -k "${port}/tcp" >/dev/null 2>&1 || true
  fi
}

wait_for_backend() {
  local attempts=20
  while (( attempts > 0 )); do
    if curl -fsS "http://127.0.0.1:${BACKEND_PORT}/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
    attempts=$((attempts - 1))
  done
  return 1
}

wait_for_frontend_port() {
  local attempts=20
  while (( attempts > 0 )); do
    if ss -ltn | grep -q ":${FRONTEND_PORT} "; then
      return 0
    fi
    sleep 1
    attempts=$((attempts - 1))
  done
  return 1
}

echo "[1/5] Stopping datat backend"
pkill -f "uvicorn backend.app.main:app --host 127.0.0.1 --port ${BACKEND_PORT}" || true
kill_port_listener "$BACKEND_PORT"

echo "[2/5] Starting datat backend"
: > "$BACKEND_LOG"
nohup ./.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port "$BACKEND_PORT" > "$BACKEND_LOG" 2>&1 &
echo $! > "$BACKEND_PID"

echo "[3/5] Stopping datat frontend"
pkill -f "streamlit run frontend/app.py" || true
kill_port_listener "$FRONTEND_PORT"

echo "[4/5] Starting datat frontend"
: > "$FRONTEND_LOG"
nohup env BACKEND_URL=http://127.0.0.1:${BACKEND_PORT} ./.venv/bin/streamlit run frontend/app.py --server.port=${FRONTEND_PORT} --server.address=127.0.0.1 --server.baseUrlPath=datat > "$FRONTEND_LOG" 2>&1 &
echo $! > "$FRONTEND_PID"

echo "[5/5] Verifying services"
if wait_for_backend; then
  echo "Backend health: OK"
else
  echo "Backend health: FAILED"
fi

if wait_for_frontend_port; then
  echo "Frontend port ${FRONTEND_PORT}: OK"
else
  echo "Frontend port ${FRONTEND_PORT}: FAILED"
fi

echo
echo "Backend health payload:"
curl -s "http://127.0.0.1:${BACKEND_PORT}/health" || true
echo
echo
echo "Backend log tail:"
tail -n 20 "$BACKEND_LOG" || true
echo
echo "Frontend log tail:"
tail -n 20 "$FRONTEND_LOG" || true
