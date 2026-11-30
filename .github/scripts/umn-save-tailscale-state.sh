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
OIDC_TOKEN="$(curl -fsS --retry 5 --retry-all-errors --retry-delay 2 --connect-timeout 5 --max-time 20 -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$OIDC_URL" | jq -er .value)"

# Admin rotates its temporary Quick Tunnel URL on each Admin workflow restart.
# Refresh the authoritative URL at save time so long-running Hosting sessions
# never try to persist state through an expired bootstrap endpoint.
if [ -n "\${GH_TOKEN:-}" ]; then
  DISCOVERY_RESPONSE="$(mktemp)"
  if curl -fsS --retry 2 --retry-delay 1 --connect-timeout 5 --max-time 15 \
      -H "Authorization: Bearer $GH_TOKEN" \
      -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/Iustin-dev2014/Minecraft-Hosting/contents/umn-gateway.json?ref=main" \
      -o "$DISCOVERY_RESPONSE"; then
    CURRENT_BOOTSTRAP_URL="$(python3 - "$DISCOVERY_RESPONSE" <<'PY'
import base64, json, re, sys
envelope=json.load(open(sys.argv[1],encoding="utf-8"))
document=json.loads(base64.b64decode(envelope["content"],validate=False).decode("utf-8"))
url=document.get("bootstrap",{}).get("url","")
if isinstance(url,str) and re.fullmatch(r"https://[a-z0-9-]+\.trycloudflare\.com",url):
    print(url)
PY
    )"
    if [ -n "$CURRENT_BOOTSTRAP_URL" ]; then
      CURRENT_HEALTH="$(curl -fsS --connect-timeout 5 --max-time 10 "$CURRENT_BOOTSTRAP_URL/health" 2>/dev/null | tr -d '\r\n' || true)"
      if [ "$CURRENT_HEALTH" = "UMN secure bootstrap relay ready" ]; then
        if [ "$CURRENT_BOOTSTRAP_URL" != "$UMN_STATE_BOOTSTRAP_URL" ]; then
          echo "[UMN] Admin bootstrap URL rotated during this Hosting session; refreshed to the current healthy endpoint."
        fi
        UMN_STATE_BOOTSTRAP_URL="$CURRENT_BOOTSTRAP_URL"
      else
        echo "[UMN] Current Admin discovery URL is not healthy yet; retaining the startup URL and retrying during the save loop."
      fi
    fi
  else
    echo "[UMN] Could not refresh Admin discovery from GitHub API; retaining the startup URL."
  fi
  rm -f "$DISCOVERY_RESPONSE"
fi

STATE_B64="$(sudo base64 -w0 "$STATE_PATH")"
PAYLOAD="$(jq -cn --arg repository_id "$UMN_REPOSITORY_ID" --arg state "$STATE_B64" '{repository_id:$repository_id,state:$state}')"
unset STATE_B64

SAVED=false
for attempt in $(seq 1 12); do
  HEALTH_BODY="$(curl -sS --connect-timeout 5 --max-time 10 "$UMN_STATE_BOOTSTRAP_URL/health" 2>/dev/null || true)"
  if [ "$HEALTH_BODY" != "UMN secure bootstrap relay ready" ]; then
    echo "[UMN] Secure state relay unavailable during save (attempt $attempt/12); retrying."
    sleep 5
    continue
  fi
  CODE="$(curl -sS --connect-timeout 10 --max-time 90 -o /tmp/umn-state-save.json -w '%{http_code}' -X PUT "$UMN_STATE_BOOTSTRAP_URL/get/tailscale-state/$UMN_INSTANCE_ID" -H "Authorization: Bearer $OIDC_TOKEN" -H "Content-Type: application/json" -d "$PAYLOAD" 2>/dev/null || true)"
  if [ "$CODE" = "200" ] && jq -e '.ok == true and .saved == true' /tmp/umn-state-save.json >/dev/null 2>&1; then
    SAVED=true
    break
  fi
  if [[ "$CODE" =~ ^4[0-9][0-9]$ ]] && [ "$CODE" != "408" ] && [ "$CODE" != "429" ]; then
    echo "::error::Admin rejected encrypted Tailscale state persistence (HTTP $CODE)."
    jq -c '{error,ok}' /tmp/umn-state-save.json 2>/dev/null || true
    break
  fi
  echo "[UMN] Encrypted state save temporarily unavailable (HTTP ${CODE:-network-error}, attempt $attempt/12); retrying."
  sleep 5
done
unset OIDC_TOKEN PAYLOAD
if [ "$SAVED" != true ]; then
  echo "::error::Admin could not confirm encrypted Tailscale state persistence after retries."
  echo "::warning::The stable device metadata lock is still committed separately; the next run will refuse replacement until state recovery."
  exit 1
fi
echo "[UMN] Persistent Tailscale identity encrypted and saved to the private Admin registry."
