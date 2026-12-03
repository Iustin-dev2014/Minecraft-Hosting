#!/usr/bin/env bash
set -u
cd "$(dirname "$0")/../.."
APP="app.py"
BACKUP="app.py.v2-backup"
STATE="runtime/update-state.json"
LOG="logs/dashboard.log"
mkdir -p logs runtime
while true; do
  if ! .venv/bin/python -m py_compile "$APP" >>"$LOG" 2>&1; then
    if [ -f "$BACKUP" ]; then mv -f "$BACKUP" "$APP"; fi
    echo "V-2.0 supervisor: app.py failed compilation; restored backup if available." >>"$LOG"
    exit 1
  fi
  .venv/bin/python "$APP" >>"$LOG" 2>&1 &
  APP_PID=$!
  HEALTHY=0
  for attempt in $(seq 1 40); do
    if curl -fsS http://127.0.0.1:8080/health >/tmp/umn-app-health.json 2>/dev/null; then
      HEALTHY=1
      break
    fi
    if ! kill -0 "$APP_PID" 2>/dev/null; then break; fi
    sleep 1
  done
  if [ "$HEALTHY" -eq 1 ]; then
    # The new process has passed its HTTP health check; its backup is no longer needed.
    if [ -f "$BACKUP" ]; then rm -f "$BACKUP"; fi
    wait "$APP_PID"
    RESULT=$?
    if [ "$RESULT" -eq 75 ]; then
      echo "V-2.0 supervisor: controlled application restart requested." >>"$LOG"
      continue
    fi
    exit "$RESULT"
  fi
  kill "$APP_PID" 2>/dev/null || true
  wait "$APP_PID" 2>/dev/null || true
  if [ -f "$BACKUP" ]; then
    mv -f "$BACKUP" "$APP"
    .venv/bin/python - <<'PY'
import json
from pathlib import Path
p=Path("runtime/update-state.json")
try:
    d=json.loads(p.read_text())
except Exception:
    d={}
d.update({"stage":"failed","percent":0,"error":"Updated dashboard failed its startup health check; previous app.py restored."})
t=p.with_suffix(".json.tmp")
t.write_text(json.dumps(d,sort_keys=True))
t.replace(p)
PY
    echo "V-2.0 supervisor: new app failed health check; rolled back to previous app.py." >>"$LOG"
    continue
  fi
  echo "V-2.0 supervisor: dashboard failed its initial health check." >>"$LOG"
  exit 1
done
