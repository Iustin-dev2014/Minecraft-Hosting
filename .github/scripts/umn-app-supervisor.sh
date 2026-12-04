#!/usr/bin/env bash
set -u
cd "$(dirname "$0")/../.."
APP="app.py"
BACKUP="app.py.v2-backup"
STATE="runtime/update-state.json"
LOG="logs/dashboard.log"
SUPERVISOR_LOG="logs/dashboard-supervisor.log"
mkdir -p logs runtime

mark_failed() {
  local reason="$1"
  python - "$STATE" "$reason" <<'PY'
import json, os, sys
from pathlib import Path
p=Path(sys.argv[1])
try:
    d=json.loads(p.read_text(encoding="utf-8"))
except Exception:
    d={}
d.update({
    "stage":"failed",
    "phase":3,
    "phase_percent":0,
    "percent":0,
    "error":sys.argv[2][:1800],
    "message":"Updated dashboard failed its startup checks; previous app.py restored. See logs/dashboard-supervisor.log for the exact cause.",
})
t=p.with_suffix(".json.tmp")
t.write_text(json.dumps(d,sort_keys=True,indent=2)+"\n",encoding="utf-8")
os.replace(t,p)
PY
}

rollback() {
  local reason="$1"
  if [ -f "$BACKUP" ]; then
    mv -f "$BACKUP" "$APP"
    mark_failed "$reason"
    echo "V-2.0 supervisor: rollback completed. Cause: $reason" >>"$SUPERVISOR_LOG"
    return 0
  fi
  mark_failed "$reason"
  echo "V-2.0 supervisor: no rollback copy exists. Cause: $reason" >>"$SUPERVISOR_LOG"
  return 1
}

while true; do
  # Verify the exact signed payload BEFORE executing it. The HTTP readiness
  # probe below checks whether the server is listening; it is not the integrity
  # check and must not be allowed to mask a payload-hash mismatch.
  VERIFY_RESULT="$(python - "$STATE" "$APP" <<'PY'
import hashlib, json, sys
from pathlib import Path
state_path, app_path = map(Path, sys.argv[1:])
try:
    state=json.loads(state_path.read_text(encoding="utf-8"))
except Exception:
    state={}
if state.get("stage") != "restarting":
    print("NO_PENDING_UPDATE")
else:
    expected=str(state.get("target_app_sha256","")).lower()
    try:
        actual=hashlib.sha256(app_path.read_bytes()).hexdigest()
    except OSError as exc:
        print(f"APP_READ_ERROR:{type(exc).__name__}:{exc}")
    else:
        if not expected:
            print(f"MISSING_EXPECTED_HASH:actual={actual}")
        elif actual != expected:
            print(f"HASH_MISMATCH:expected={expected}:actual={actual}")
        else:
            print(f"PAYLOAD_HASH_OK:{actual}")
PY
)"
  echo "V-2.0 supervisor: pre-start integrity check: $VERIFY_RESULT" >>"$SUPERVISOR_LOG"
  case "$VERIFY_RESULT" in
    HASH_MISMATCH:*|MISSING_EXPECTED_HASH:*|APP_READ_ERROR:*)
      if ! rollback "Signed update integrity check failed before startup: $VERIFY_RESULT"; then exit 1; fi
      continue
      ;;
  esac

  if ! .venv/bin/python -m py_compile "$APP" >>"$LOG" 2>&1; then
    COMPILE_ERROR="$(tail -n 50 "$LOG" 2>/dev/null || true)"
    if ! rollback "Python compilation failed before dashboard startup. Last log lines: $COMPILE_ERROR"; then exit 1; fi
    continue
  fi

  PYTHONFAULTHANDLER=1 .venv/bin/python "$APP" >>"$LOG" 2>&1 &
  APP_PID=$!
  HEALTHY=0
  LAST_HTTP="not-started"
  LAST_BODY=""
  LAST_CURL_ERROR=""
  # Give slower releases up to 90 seconds to bind their HTTP listener.
  for attempt in $(seq 1 90); do
    if ! kill -0 "$APP_PID" 2>/dev/null; then
      LAST_HTTP="process-exited"
      break
    fi
    LAST_HTTP="$(curl --silent --show-error --connect-timeout 2 --max-time 4 \
      -o /tmp/umn-app-health-body -w '%{http_code}' \
      http://127.0.0.1:8080/ 2>/tmp/umn-app-health-curl.err || true)"
    LAST_BODY="$(head -c 1000 /tmp/umn-app-health-body 2>/dev/null || true)"
    LAST_CURL_ERROR="$(cat /tmp/umn-app-health-curl.err 2>/dev/null || true)"
    if [ "$LAST_HTTP" = "200" ]; then
      HEALTHY=1
      break
    fi
    sleep 1
  done

  if [ "$HEALTHY" -eq 1 ]; then
    # Finalize the update only after the actual dashboard root route responds
    # AND the exact signed app.py payload still matches.
    if ! python - "$STATE" "$APP" <<'PY'
import hashlib, json, os, sys
from datetime import datetime, timezone
from pathlib import Path
state_path, app_path = map(Path, sys.argv[1:])
try:
    d=json.loads(state_path.read_text(encoding="utf-8"))
except Exception:
    d={}
if d.get("stage") == "restarting":
    expected=str(d.get("target_app_sha256","")).lower()
    actual=hashlib.sha256(app_path.read_bytes()).hexdigest()
    if not expected or actual != expected:
        print(f"FINAL_HASH_MISMATCH expected={expected} actual={actual}", file=sys.stderr)
        raise SystemExit(2)
    d.update({
        "stage":"installed", "phase":3, "phase_percent":100, "percent":100,
        "installed_version":d.get("version",d.get("installed_version","beta_v2.0")),
        "installed_app_sha256":actual,
        "installed_at":datetime.now(timezone.utc).isoformat(),
        "message":"Update installed successfully. Dashboard root route is responding and the exact signed app.py SHA-256 is verified.",
        "updated_at":datetime.now(timezone.utc).isoformat(),
    })
    tmp=state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    os.replace(tmp,state_path)
    print(f"UPDATE_INSTALLED version={d['installed_version']} sha256={actual}")
else:
    print("Dashboard startup healthy; no pending update finalization.")
PY
    then
      kill "$APP_PID" 2>/dev/null || true
      wait "$APP_PID" 2>/dev/null || true
      FINAL_ERROR="$(tail -n 60 "$LOG" 2>/dev/null || true)"
      if ! rollback "Dashboard answered HTTP 200 but final signed-payload verification failed. $FINAL_ERROR"; then exit 1; fi
      continue
    fi
    # Only now is the backup safe to remove.
    if [ -f "$BACKUP" ]; then rm -f "$BACKUP"; fi
    wait "$APP_PID"
    RESULT=$?
    if [ "$RESULT" -eq 75 ]; then
      echo "V-2.0 supervisor: controlled application restart requested." >>"$SUPERVISOR_LOG"
      continue
    fi
    exit "$RESULT"
  fi

  PROCESS_STATE="alive"
  APP_EXIT_CODE="not-exited"
  if ! kill -0 "$APP_PID" 2>/dev/null; then
    PROCESS_STATE="exited"
    wait "$APP_PID"
    APP_EXIT_CODE=$?
  fi
  APP_LOG_TAIL="$(tail -n 100 "$LOG" 2>/dev/null || true)"
  FAILURE="Dashboard root readiness check failed after 90 seconds. Last HTTP result: $LAST_HTTP. Process: $PROCESS_STATE. Exit code: $APP_EXIT_CODE. curl error: $LAST_CURL_ERROR. Response: $LAST_BODY. Recent app log: $APP_LOG_TAIL"
  kill "$APP_PID" 2>/dev/null || true
  wait "$APP_PID" 2>/dev/null || true
  if ! rollback "$FAILURE"; then exit 1; fi
done
