#!/usr/bin/env bash
set -euo pipefail
mkdir -p logs runtime .github
STATE_PATH="/var/lib/tailscale/tailscaled.state"
# The Ubuntu package does not always create its state directory on a fresh
# GitHub-hosted runner. Create it before tailscaled starts so the non-ephemeral
# node identity is actually written to disk and can be encrypted by Admin.
sudo install -d -m 0700 /var/lib/tailscale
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
    raise SystemExit("Saved UMN Tailscale device identity is incomplete.")
PY
fi
STATE_OIDC_URL="${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=urn:umn-tailscale-state-v1"
STATE_OIDC_TOKEN="$(curl -fsS -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$STATE_OIDC_URL" | jq -er .value)"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out runtime/umn-state-session.key >/dev/null 2>&1
chmod 600 runtime/umn-state-session.key
openssl pkey -in runtime/umn-state-session.key -pubout -out runtime/umn-state-session.pub >/dev/null 2>&1
RESTORE_PAYLOAD="$(jq -cn --arg repository_id "$UMN_REPOSITORY_ID" --rawfile public_key runtime/umn-state-session.pub '{repository_id:$repository_id,public_key:$public_key}')"
RESTORE_CODE="$(curl -sS --connect-timeout 10 --max-time 45 -o runtime/umn-state-restore.json -w '%{http_code}' -X POST "$UMN_STATE_BOOTSTRAP_URL/get/tailscale-state/$UMN_INSTANCE_ID/restore" -H "Authorization: Bearer $STATE_OIDC_TOKEN" -H "Content-Type: application/json" -d "$RESTORE_PAYLOAD")"
if [ "$RESTORE_CODE" = "200" ]; then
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
  curl -fsSL https://tailscale.com/install.sh | sh
  sudo systemctl stop tailscaled || true
  sudo install -d -m 0700 /var/lib/tailscale
  sudo install -m 0600 runtime/tailscaled.state.restored "$STATE_PATH"
  sudo systemctl start tailscaled
  sudo tailscale up --hostname="$UMN_INSTANCE_ID" --advertise-tags=tag:umn-instance --accept-dns=false --operator="$USER"
  echo "[UMN] Restored the existing non-ephemeral Tailscale device identity; no new device was registered."
elif [ "$RESTORE_CODE" = "404" ]; then
  if [ -f .github/umn-tailscale-device.json ]; then
    DEVICE_ID="$(python3 -c 'import json; print(json.load(open(".github/umn-tailscale-device.json")).get("device_id","unknown"))')"
    DEVICE_IP="$(python3 -c 'import json; print(json.load(open(".github/umn-tailscale-device.json")).get("tailscale_ip","unknown"))')"
    echo "::error::Repository metadata identifies existing Tailscale device $DEVICE_ID ($DEVICE_IP), but Admin has no encrypted state. Refusing to create a duplicate."
    echo "::error::This orphaned device must be removed from Tailscale Admin Console before clearing .github/umn-tailscale-device.json and registering a replacement."
    exit 1
  fi
  echo "[UMN] No previous persistent device state exists; creating the first non-ephemeral identity."
  curl -fsSL https://tailscale.com/install.sh | sh
  TS_OIDC_URL="${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=$TS_AUDIENCE"
  TS_OIDC_TOKEN="$(curl -fsS -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$TS_OIDC_URL" | jq -er .value)"
  sudo systemctl start tailscaled
  sudo tailscale up --client-id="${TS_CLIENT_ID}?ephemeral=false&preauthorized=true" --id-token="$TS_OIDC_TOKEN" --advertise-tags=tag:umn-instance --hostname="$UMN_INSTANCE_ID" --accept-dns=false
  unset TS_OIDC_TOKEN
  echo "[UMN] First persistent Tailscale device registration completed."
else
  echo "::error::Admin rejected or could not serve the persistent Tailscale identity (HTTP $RESTORE_CODE)."
  cat runtime/umn-state-restore.json || true
  exit 1
fi
unset STATE_OIDC_TOKEN
sudo tailscale set --operator="$USER" --accept-dns=false
TS_IP=""
for attempt in $(seq 1 30); do
  TS_IP="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
  if [ -n "$TS_IP" ]; then break; fi
  sleep 2
done
if [ -z "$TS_IP" ]; then
  echo "::error::Persistent Tailscale device did not become online."
  tailscale status || true
  exit 1
fi
tailscale status --json > runtime/umn-tailscale-status.json
python3 - "$UMN_INSTANCE_ID" "$TS_IP" <<'PY'
import json, sys
from pathlib import Path
data=json.loads(Path("runtime/umn-tailscale-status.json").read_text())
self_data=data.get("Self",{})
record={
  "schema_version":1,
  "instance_id":sys.argv[1],
  "device_id":str(self_data.get("ID","")),
  "hostname":str(self_data.get("HostName",sys.argv[1])),
  "tailscale_ip":sys.argv[2],
  "tag":"tag:umn-instance",
  "identity":"persistent-non-ephemeral",
  "state_storage":"encrypted-in-private-admin"
}
if not record["device_id"]:
  raise SystemExit("Tailscale did not report a stable device ID.")
metadata_path=Path(".github/umn-tailscale-device.json")
if metadata_path.exists():
  previous=json.loads(metadata_path.read_text())
  if previous.get("device_id") != record["device_id"] or previous.get("tailscale_ip") != record["tailscale_ip"]:
    raise SystemExit("Restored Tailscale identity does not match the repository device record; refusing a replacement device.")
metadata_path.write_text(json.dumps(record,indent=2)+"\n")
print("UMN persistent device metadata updated (no private state or keys included).")
PY
echo "UMN_STATE_BOOTSTRAP_URL=$UMN_STATE_BOOTSTRAP_URL" >> "$GITHUB_ENV"
echo "UMN_TAILSCALE_STATE_PATH=$STATE_PATH" >> "$GITHUB_ENV"
echo "UMN_TAILSCALE_IP=$TS_IP" >> "$GITHUB_ENV"
echo "[UMN] Persistent Tailscale device is online at $TS_IP."
