#!/usr/bin/env bash
set -euo pipefail

STATE_PATH="${UMN_TAILSCALE_STATE_PATH:-/var/lib/tailscale/tailscaled.state}"
STATE_FOUND=false
for attempt in $(seq 1 30); do
  if sudo test -s "$STATE_PATH"; then STATE_FOUND=true; break; fi
  sleep 1
done
if [ "$STATE_FOUND" != true ]; then
  echo "::error::Tailscale connected, but its persistent state file was not created at $STATE_PATH."
  sudo systemctl show tailscaled --property=ExecStart --value 2>&1 || true
  sudo find /var/lib/tailscale /var/cache/tailscale /run/tailscale -maxdepth 3 -type f -printf '%p (%s bytes)\\n' 2>/dev/null || true
  sudo systemctl status tailscaled --no-pager 2>&1 | tail -n 35 || true
  exit 1
fi

mkdir -p runtime
trap 'rm -f runtime/umn-tailscale-state.b64' EXIT
sudo base64 -w0 "$STATE_PATH" > runtime/umn-tailscale-state.b64
chmod 600 runtime/umn-tailscale-state.b64
STATE_OIDC_URL="${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=urn:umn-tailscale-state-v1"
STATE_OIDC_TOKEN="$(curl -fsS --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 5 --max-time 20 -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$STATE_OIDC_URL" | jq -er .value)"
export UMN_STATE_OIDC_TOKEN="$STATE_OIDC_TOKEN"
.venv/bin/python .github/scripts/umn-state-github-bridge.py save \
  --instance-id "$UMN_INSTANCE_ID" \
  --repository-id "$UMN_REPOSITORY_ID" \
  --state-b64-file runtime/umn-tailscale-state.b64 \
  --output runtime/umn-state-save.json \
  --status-file runtime/umn-state-save.status
SAVE_CODE="$(cat runtime/umn-state-save.status)"
unset UMN_STATE_OIDC_TOKEN STATE_OIDC_TOKEN
if [ "$SAVE_CODE" != "200" ] || ! jq -e '.ok == true and .saved == true' runtime/umn-state-save.json >/dev/null 2>&1; then
  echo "::error::Private Admin did not confirm encrypted Tailscale state persistence (HTTP $SAVE_CODE)."
  jq -c '{error,ok,message}' runtime/umn-state-save.json 2>/dev/null || true
  exit 1
fi
echo "[UMN] Persistent Tailscale identity encrypted and saved to the private Admin repository through the GitHub Contents bridge."
