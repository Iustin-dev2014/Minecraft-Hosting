#!/usr/bin/env bash
set -euo pipefail
STATE_PATH="${UMN_TAILSCALE_STATE_PATH:-/var/lib/tailscale/tailscaled.state}"
# tailscaled persists state asynchronously after first registration. Wait for the
# daemon's configured state file rather than racing the initial disk flush.
STATE_FOUND=false
for attempt in $(seq 1 30); do
  if sudo test -s "$STATE_PATH"; then
    STATE_FOUND=true
    break
  fi
  sleep 1
done
if [ "$STATE_FOUND" != true ]; then
  echo "::error::Tailscale connected, but its persistent state file was not created at $STATE_PATH."
  echo "[UMN] tailscaled systemd configuration:"
  sudo systemctl show tailscaled --property=ExecStart --value 2>&1 || true
  echo "[UMN] Tailscale state directory:"
  sudo find /var/lib/tailscale /var/cache/tailscale /run/tailscale -maxdepth 3 -type f -printf '%p (%s bytes)\\n' 2>/dev/null || true
  echo "[UMN] tailscaled service status:"
  sudo systemctl status tailscaled --no-pager 2>&1 | tail -n 35 || true
  exit 1
fi
echo "[UMN] Confirmed persistent Tailscale state file exists at $STATE_PATH."
OIDC_URL="${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=urn:umn-tailscale-state-v1"
OIDC_TOKEN="$(curl -fsS -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$OIDC_URL" | jq -er .value)"
STATE_B64="$(sudo base64 -w0 "$STATE_PATH")"
PAYLOAD="$(jq -cn --arg repository_id "$UMN_REPOSITORY_ID" --arg state "$STATE_B64" '{repository_id:$repository_id,state:$state}')"
unset STATE_B64
CODE="$(curl -sS --connect-timeout 10 --max-time 90 -o /tmp/umn-state-save.json -w '%{http_code}' -X PUT "$UMN_STATE_BOOTSTRAP_URL/get/tailscale-state/$UMN_INSTANCE_ID" -H "Authorization: Bearer $OIDC_TOKEN" -H "Content-Type: application/json" -d "$PAYLOAD")"
unset OIDC_TOKEN PAYLOAD
if [ "$CODE" != "200" ] || ! jq -e '.ok == true and .saved == true' /tmp/umn-state-save.json >/dev/null; then
  echo "::error::Admin could not persist the encrypted Tailscale device state (HTTP $CODE)."
  cat /tmp/umn-state-save.json || true
  exit 1
fi
echo "[UMN] Persistent Tailscale identity encrypted and saved to the private Admin registry."
