#!/usr/bin/env bash
set -euo pipefail
mkdir -p logs runtime .github
STATE_PATH="/var/lib/tailscale/tailscaled.state"
RESTORED_STATE=false
REPLACEMENT_ALLOWED=false
# The Ubuntu package does not always create its state directory on a fresh
# GitHub-hosted runner. Create it before tailscaled starts so the non-ephemeral
# node identity is actually written to disk and can be encrypted by Admin.
sudo install -d -m 0700 /var/lib/tailscale

# Repository metadata is a safety lock, not authority to create a new node.
# If Admin has lost the encrypted state, keep this record and refuse replacement.
if [ -f .github/umn-tailscale-device.json ]; then
  python3 - "$UMN_INSTANCE_ID" <<'PY'
import json, sys
from pathlib import Path
record=json.loads(Path(".github/umn-tailscale-device.json").read_text())
if record.get("schema_version") != 1 or record.get("instance_id") != sys.argv[1]:
    raise SystemExit("Saved UMN Tailscale device metadata does not match this repository instance.")
if record.get("tag") != "tag:umn-instance" or record.get("identity") != "persistent-non-ephemeral":
    raise SystemExit("Saved UMN Tailscale device metadata is invalid; refusing to create a replacement device.")
if not record.get("device_id") or not record.get("tailscale_ip"):
    raise SystemExit("Saved UMN Tailscale device identity is incomplete; refusing replacement.")
PY
fi

STATE_OIDC_URL="${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=urn:umn-tailscale-state-v1"
STATE_OIDC_TOKEN="$(curl -fsS --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 5 --max-time 20 -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$STATE_OIDC_URL" | jq -er .value)"
export UMN_STATE_OIDC_TOKEN="$STATE_OIDC_TOKEN"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out runtime/umn-state-session.key >/dev/null 2>&1
chmod 600 runtime/umn-state-session.key
openssl pkey -in runtime/umn-state-session.key -pubout -out runtime/umn-state-session.pub >/dev/null 2>&1
SAVED_DEVICE_ID=""
if [ -f .github/umn-tailscale-device.json ]; then
  SAVED_DEVICE_ID="$(python3 -c 'import json; print(json.load(open(".github/umn-tailscale-device.json")).get("device_id",""))')"
fi

# The public repository carries only an encrypted request and a response
# encrypted to this run's ephemeral RSA key. Admin validates the GitHub OIDC
# token and keeps the actual Tailscale state in its private repository.
python3 .github/scripts/umn-state-github-bridge.py restore \
  --instance-id "$UMN_INSTANCE_ID" \
  --repository-id "$UMN_REPOSITORY_ID" \
  --client-private-key runtime/umn-state-session.key \
  --client-public-key runtime/umn-state-session.pub \
  --previous-device-id "$SAVED_DEVICE_ID" \
  --output runtime/umn-state-restore.json \
  --status-file runtime/umn-state-restore.status
RESTORE_CODE="$(cat runtime/umn-state-restore.status)"
if [ "$RESTORE_CODE" = "200" ] && jq -e --arg instance "$UMN_INSTANCE_ID" '.ok == true and .instance_id == $instance and (.wrapped_key | type == "string") and (.nonce | type == "string") and (.ciphertext | type == "string")' runtime/umn-state-restore.json >/dev/null 2>&1; then
  VALID_RESTORE_RESPONSE=true
elif [ "$RESTORE_CODE" = "404" ] && jq -e '.error == "state_not_found"' runtime/umn-state-restore.json >/dev/null 2>&1; then
  VALID_RESTORE_RESPONSE=true
else
  echo "::error::Private Admin rejected or failed to confirm the encrypted Tailscale identity restore (HTTP $RESTORE_CODE)."
  jq -c '{error,ok,message,device_id,tailscale_ips}' runtime/umn-state-restore.json 2>/dev/null || true
  exit 1
fi
unset UMN_STATE_OIDC_TOKEN STATE_OIDC_TOKEN
sudo tailscale set --operator="$USER" --accept-dns=false --ssh

# Tailscale may acknowledge "up" before its local status snapshot has
# converged to BackendState=Running and the final tag/IP set. Poll the same
# restored device instead of treating this short propagation window as failure.
TS_IP=""
IDENTITY_READY=false
for attempt in $(seq 1 30); do
  TS_IP="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
  if [ -n "$TS_IP" ] && tailscale status --json > runtime/umn-tailscale-status.json 2>/dev/null; then
    if python3 - "$UMN_INSTANCE_ID" "$TS_IP" "$REPLACEMENT_ALLOWED" <<'PY'
import json, sys
from pathlib import Path
data=json.loads(Path("runtime/umn-tailscale-status.json").read_text())
self_data=data.get("Self",{})
record=json.loads(Path(".github/umn-tailscale-device.json").read_text()) if Path(".github/umn-tailscale-device.json").exists() else {}
expected_id=str(record.get("device_id",""))
actual_id=str(self_data.get("ID",""))
replacement_allowed=sys.argv[3].lower()=="true"
valid=(
  str(data.get("BackendState","")).lower()=="running"
  and bool(actual_id)
  and (replacement_allowed or not expected_id or actual_id==expected_id)
  and str(self_data.get("HostName",""))==sys.argv[1]
  and "tag:umn-instance" in (self_data.get("Tags") or [])
  and sys.argv[2] in (self_data.get("TailscaleIPs") or [])
  and self_data.get("Online") is not False
)
sys.exit(0 if valid else 1)
PY
    then
      IDENTITY_READY=true
      break
    fi
  fi
  sleep 2
done

if [ "$IDENTITY_READY" != true ]; then
  python3 - "$UMN_INSTANCE_ID" "$TS_IP" <<'PY'
import json, sys
from pathlib import Path
try:
    data=json.loads(Path("runtime/umn-tailscale-status.json").read_text())
except Exception:
    data={}
self_data=data.get("Self",{})
saved={}
try:
    saved=json.loads(Path(".github/umn-tailscale-device.json").read_text())
except Exception:
    pass
print("[UMN] Tailscale postflight did not converge after 60 seconds; identity was not replaced.")
print(json.dumps({
    "backend_state":data.get("BackendState"),
    "expected_device_id":saved.get("device_id"),
    "actual_device_id":self_data.get("ID"),
    "expected_hostname":sys.argv[1],
    "actual_hostname":self_data.get("HostName"),
    "expected_ip":sys.argv[2],
    "actual_ips":self_data.get("TailscaleIPs"),
    "tags":self_data.get("Tags"),
    "online":self_data.get("Online"),
},sort_keys=True))
PY
  echo "::error::Restored Tailscale device did not reach its verified online state; refusing to register a replacement."
  exit 1
fi

python3 - "$UMN_INSTANCE_ID" "$TS_IP" "$RESTORED_STATE" "$REPLACEMENT_ALLOWED" <<'PY'
import json, sys
from pathlib import Path
data=json.loads(Path("runtime/umn-tailscale-status.json").read_text())
self_data=data.get("Self",{})
record={
  "schema_version":1,
  "instance_id":sys.argv[1],
  "device_id":str(self_data.get("ID","")),
  "hostname":str(self_data.get("HostName","")),
  "tailscale_ip":sys.argv[2],
  "tag":"tag:umn-instance",
  "identity":"persistent-non-ephemeral",
  "state_storage":"encrypted-in-private-admin"
}
if (str(data.get("BackendState","")).lower()!="running"
        or not record["device_id"]
        or record["hostname"]!=sys.argv[1]
        or "tag:umn-instance" not in (self_data.get("Tags") or [])
        or sys.argv[2] not in (self_data.get("TailscaleIPs") or [])
        or self_data.get("Online") is False):
  raise SystemExit("Tailscale device failed final BackendState, ID, hostname, tag, IP, or Online verification.")
metadata_path=Path(".github/umn-tailscale-device.json")
if metadata_path.exists():
  previous=json.loads(metadata_path.read_text())
  if previous.get("device_id") != record["device_id"]:
    if sys.argv[4].lower() != "true":
      raise SystemExit("Restored Tailscale identity does not match the repository device record; refusing an unverified replacement.")
    print(f"[UMN] Replacing stale metadata only after Admin confirmed old Device ID {previous.get('device_id')} is absent from the tailnet.")
  elif sys.argv[3]=="true" and previous.get("tailscale_ip") and previous.get("tailscale_ip") != record["tailscale_ip"]:
    print(f"[UMN] Existing device IP changed from {previous['tailscale_ip']} to {record['tailscale_ip']}; preserving the same verified Device ID.")
metadata_path.write_text(json.dumps(record,indent=2)+"\n")
print(f"[UMN] Persistent device metadata verified for Device ID {record['device_id']}.")
PY
echo "UMN_STATE_BOOTSTRAP_URL=$UMN_STATE_BOOTSTRAP_URL" >> "$GITHUB_ENV"
echo "UMN_TAILSCALE_STATE_PATH=$STATE_PATH" >> "$GITHUB_ENV"
echo "UMN_TAILSCALE_IP=$TS_IP" >> "$GITHUB_ENV"
echo "[UMN] Persistent Tailscale device is online at $TS_IP."
