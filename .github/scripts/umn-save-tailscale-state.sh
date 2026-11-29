#!/usr/bin/env bash
set -euo pipefail
STATE_PATH="${UMN_TAILSCALE_STATE_PATH:-/var/lib/tailscale/tailscaled.state}"
if ! sudo test -s "$STATE_PATH"; then
  echo "::error::Persistent Tailscale state file is missing; refusing to finish without saving device identity."
  exit 1
fi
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
