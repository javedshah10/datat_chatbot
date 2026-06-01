# Small Guard - datat_chatbot

## Purpose
Keep `datat_chatbot` isolated so the existing Joodei app is never impacted.

## Do Not Touch
- `/var/www/anam/frontend`
- `anam-backend.service`
- Existing nginx `/api` proxy for Joodei
- System Node version used by Joodei

## datat_chatbot Scope Only
- App path: `/root/chatbot/db_chatbot/datat_chatbot`
- Backend: `127.0.0.1:8010`
- Frontend: `127.0.0.1:8510` with base path `/datat`
- Env file: `/root/chatbot/db_chatbot/datat_chatbot/.env`

## Preflight Checks
1. Confirm `.env` exists and has `SUPABASE_DB_URL`.
2. Ensure DB password is URL-encoded (`#` must be `%23`).
3. Confirm DNS resolves Supabase host (`getent hosts <host>`).
4. Confirm Joodei service status:
   - `systemctl is-active anam-backend.service`

## Safe Restart (Only datat_chatbot)
```bash
cd /root/chatbot/db_chatbot/datat_chatbot

pkill -f "uvicorn backend.app.main:app --host 127.0.0.1 --port 8010" || true
pkill -f "streamlit run frontend/app.py --server.port=8510" || true

nohup ./.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 8010 > run_logs/backend_8010.log 2>&1 & echo $! > run_logs/backend_8010.pid
nohup env BACKEND_URL=http://127.0.0.1:8010 ./.venv/bin/streamlit run frontend/app.py --server.port=8510 --server.address=127.0.0.1 --server.baseUrlPath=datat > run_logs/frontend_8510.log 2>&1 & echo $! > run_logs/frontend_8510.pid
```

## Post-Restart Validation
```bash
curl -s http://127.0.0.1:8010/health
curl -s http://127.0.0.1:8010/datasets
tail -n 30 run_logs/backend_8010.log
tail -n 30 run_logs/frontend_8510.log
```

## Troubleshooting
- If `/datasets` is empty or unavailable, check DB DNS first (not frontend cache first).
- If frontend is down with `command not found`, verify startup command formatting is single-line.
- If `address already in use`, stop duplicate processes and restart once.
