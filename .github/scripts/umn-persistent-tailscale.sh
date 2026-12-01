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
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out runtime/umn-state-session.key >/dev/null 2>&1
chmod 600 runtime/umn-state-session.key
openssl pkey -in runtime/umn-state-session.key -pubout -out runtime/umn-state-session.pub >/dev/null 2>&1
SAVED_DEVICE_ID=""
if [ -f .github/umn-tailscale-device.json ]; then
  SAVED_DEVICE_ID="$(python3 -c 'import json; print(json.load(open(".github/umn-tailscale-device.json")).get("device_id",""))')"
fi
RESTORE_PAYLOAD="$(jq -cn --arg repository_id "$UMN_REPOSITORY_ID" --arg previous_device_id "$SAVED_DEVICE_ID" --rawfile public_key runtime/umn-state-session.pub '{repository_id:$repository_id,previous_device_id:$previous_device_id,public_key:$public_key}')"

# The Admin API returns state_not_found only after checking its live Tailscale
# peer map against BOTH the saved immutable Device ID and stable instance hostname.
# Any matching peer is a hard stop; an absent peer permits a verified replacement.
RESTORE_CODE=""
VALID_RESTORE_RESPONSE=false
for attempt in $(seq 1 12); do
  HEALTH_BODY="$(curl -sS --connect-timeout 5 --max-time 10 "$UMN_STATE_BOOTSTRAP_URL/health" 2>/dev/null || true)"
  if [ "$HEALTH_BODY" != "UMN secure bootstrap relay ready" ]; then
    echo "[UMN] Secure state relay is not healthy yet (attempt $attempt/12); retrying without changing Tailscale identity."
    sleep 5
    continue
  fi

  RESTORE_CODE="$(curl -sS --connect-timeout 10 --max-time 45 -o runtime/umn-state-restore.json -w '%{http_code}' -X POST "$UMN_STATE_BOOTSTRAP_URL/get/tailscale-state/$UMN_INSTANCE_ID/restore" -H "Authorization: Bearer $STATE_OIDC_TOKEN" -H "Content-Type: application/json" -d "$RESTORE_PAYLOAD" 2>/dev/null || true)"
  if [ "$RESTORE_CODE" = "200" ] && jq -e --arg instance "$UMN_INSTANCE_ID" '.ok == true and .instance_id == $instance and (.wrapped_key | type == "string") and (.nonce | type == "string") and (.ciphertext | type == "string")' runtime/umn-state-restore.json >/dev/null 2>&1; then
    VALID_RESTORE_RESPONSE=true
    break
  fi
  if [ "$RESTORE_CODE" = "404" ] && jq -e '.error == "state_not_found"' runtime/umn-state-restore.json >/dev/null 2>&1; then
    VALID_RESTORE_RESPONSE=true
    break
  fi
  if [[ "$RESTORE_CODE" =~ ^4[0-9][0-9]$ ]] && [ "$RESTORE_CODE" != "408" ] && [ "$RESTORE_CODE" != "429" ]; then
    echo "::error::Admin rejected the persistent identity restore (HTTP $RESTORE_CODE); refusing to register a replacement."
    jq -c '{error,ok,message,device_id,tailscale_ips}' runtime/umn-state-restore.json 2>/dev/null || true
    exit 1
  fi
  if [[ "${RESTORE_CODE:-}" =~ ^5[0-9][0-9]$ ]]; then
    if jq -e 'type == "object"' runtime/umn-state-restore.json >/dev/null 2>&1; then
      jq -c '{error,detail,ok}' runtime/umn-state-restore.json 2>/dev/null || true
    else
      python3 - <<'PY'
from pathlib import Path
body=Path("runtime/umn-state-restore.json").read_text(errors="replace")[:320]
print("[UMN] Bootstrap HTTP 5xx response preview: " + " ".join(body.split()))
PY
    fi
  fi
  echo "[UMN] Bootstrap restore temporarily unavailable or returned a non-JSON response (HTTP ${RESTORE_CODE:-network-error}, attempt $attempt/12). Retrying; no new device will be created."
  sleep 5
done
unset RESTORE_PAYLOAD
if [ "$VALID_RESTORE_RESPONSE" != true ]; then
  echo "::error::Secure Admin bootstrap did not return a valid authenticated JSON response after 12 attempts. Existing device identity was left untouched."
  exit 1
fi

if [ "$RESTORE_CODE" = "200" ]; then
  RESTORED_STATE=true
  python3 - <<'PY'
import base64, json
from pathlib import Path
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
envelope=json.loads(Path("runtime/umn-state-restore.json").read_text())
private=serialization.load_pem_private_key(Path("runtime/umn-state-session.key").read_bytes(),password=None)
wrapped=base64.b64decode(envelope["wrapped_key"],validate=True)
key=private.decrypt(wrapped,padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
nonce=base64.b64decode(envelope["nonce"],validate=True)
ciphertext=base64.b64decode(envelope["ciphertext"],validate=True)
state=AESGCM(key).decrypt(nonce,ciphertext,envelope["instance_id"].encode())
if not state or len(state)>8*1024*1024:
    raise SystemExit("Restored Tailscale state has an invalid size.")
Path("runtime/tailscaled.state.restored").write_bytes(state)
print(f"[UMN] Decrypted persistent Tailscale state securely ({len(state)} bytes).")
PY
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 https://tailscale.com/install.sh | sh
  sudo systemctl stop tailscaled || true
  sudo install -d -m 0700 /var/lib/tailscale
  sudo install -m 0600 runtime/tailscaled.state.restored "$STATE_PATH"
  sudo systemctl start tailscaled

  # Before asking tailscaled to reconnect, inspect the identity already present
  # in the restored daemon state. A mismatch is a hard stop, never a new login.
  if [ -f .github/umn-tailscale-device.json ]; then
    IDENTITY_READY=false
    for attempt in $(seq 1 15); do
      if tailscale status --json > runtime/umn-tailscale-preflight.json 2>/dev/null &&
         jq -e '.Self.ID and (.Self.ID | tostring | length > 0)' runtime/umn-tailscale-preflight.json >/dev/null 2>&1; then
        IDENTITY_READY=true
        break
      fi
      sleep 1
    done
    if [ "$IDENTITY_READY" != true ]; then
      sudo systemctl stop tailscaled || true
      echo "::error::Restored Tailscale state did not expose its saved Self ID; refusing to authenticate or create a replacement."
      exit 1
    fi
    python3 - <<'PY'
import json
from pathlib import Path
saved=json.loads(Path(".github/umn-tailscale-device.json").read_text())
live=json.loads(Path("runtime/umn-tailscale-preflight.json").read_text())
expected=str(saved.get("device_id",""))
actual=str(live.get("Self",{}).get("ID",""))
if not expected or actual != expected:
    raise SystemExit(f"Restored Tailscale state ID mismatch (saved={expected or 'missing'}, restored={actual or 'missing'}); refusing to run tailscale up.")
print(f"[UMN] Preflight confirmed the restored daemon contains the saved device ID {actual}.")
PY
  fi

  sudo tailscale up --hostname="$UMN_INSTANCE_ID" --advertise-tags=tag:umn-instance --accept-dns=false --operator="$USER" --ssh
  echo "[UMN] Restored the existing non-ephemeral Tailscale device identity; no new device was registered."
elif [ "$RESTORE_CODE" = "404" ]; then
  if [ -f .github/umn-tailscale-device.json ]; then
    DEVICE_ID="$SAVED_DEVICE_ID"
    DEVICE_IP="$(python3 -c 'import json; print(json.load(open(".github/umn-tailscale-device.json")).get("tailscale_ip","unknown"))')"
    REPLACEMENT_ALLOWED=true
    echo "::warning::Admin verified that the saved device $DEVICE_ID ($DEVICE_IP) is ABSENT from the tailnet and no encrypted state exists."
    echo "[UMN] A replacement is permitted. The old metadata lock remains intact until the new node is online and verified."
  else
    echo "[UMN] Admin confirmed that no previous state or matching tailnet device exists; creating the first non-ephemeral identity."
  fi
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 https://tailscale.com/install.sh | sh
  TS_OIDC_URL="${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=$TS_AUDIENCE"
  TS_OIDC_TOKEN="$(curl -fsS --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 5 --max-time 20 -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$TS_OIDC_URL" | jq -er .value)"
  sudo systemctl start tailscaled
  sudo tailscale up --client-id="${TS_CLIENT_ID}?ephemeral=false&preauthorized=true" --id-token="$TS_OIDC_TOKEN" --advertise-tags=tag:umn-instance --hostname="$UMN_INSTANCE_ID" --accept-dns=false --ssh
  unset TS_OIDC_TOKEN
  if [ "$REPLACEMENT_ALLOWED" = true ]; then
    echo "[UMN] Replacement registration completed after Admin confirmed the previous Device ID is absent."
  else
    echo "[UMN] First persistent Tailscale device registration completed."
  fi
else
  echo "::error::Unexpected Admin restore result (HTTP $RESTORE_CODE); refusing to register a replacement."
  exit 1
fi
unset STATE_OIDC_TOKEN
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
