#!/usr/bin/env python3
"""Client for the encrypted, private-key-authenticated UMN GitHub Contents bridge."""
import argparse
import base64
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO = "Iustin-dev2014/Minecraft-Hosting"
BRANCH = "main"
REQUEST_DIR = ".umn-state-bridge/requests"
RESPONSE_DIR = ".umn-state-bridge/responses"
REQ_LABEL = b"UMN-STATE-GITHUB-BRIDGE-v1"
RESP_LABEL = b"UMN-STATE-GITHUB-BRIDGE-RESP-v1"
MAX_FILE = 900_000


def fail(message):
    raise SystemExit("[UMN] " + message)


def headers():
    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        fail("GITHUB_TOKEN is unavailable; cannot use the encrypted state bridge.")
    return {"Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28"}


def get_file(path):
    url = f"https://api.github.com/repos/{REPO}/contents/{path}"
    last_error = "unknown GitHub Contents API error"
    for attempt in range(1, 7):
        try:
            r = requests.get(url, headers=headers(), params={"ref": BRANCH}, timeout=25)
            if r.status_code == 404:
                return None
            if r.status_code == 200:
                return r.json()
            if r.status_code not in {408, 429, 500, 502, 503, 504}:
                fail(f"GitHub state bridge read failed for {path} (HTTP {r.status_code}).")
            last_error = f"HTTP {r.status_code}"
        except requests.RequestException as exc:
            last_error = f"{type(exc).__name__}: {str(exc)[:240]}"
        if attempt < 6:
            time.sleep(min(2 ** (attempt - 1), 20))
    fail(f"GitHub state bridge read failed for {path} after six retries: {last_error}.")

def put_file(path, raw, message):
    if len(raw) > MAX_FILE:
        fail(f"Encrypted bridge request is too large for the GitHub Contents transport ({len(raw)} bytes).")
    url = f"https://api.github.com/repos/{REPO}/contents/{path}"
    last_error = "unknown GitHub Contents API error"
    retryable = {408, 409, 422, 429, 500, 502, 503, 504}
    for attempt in range(1, 7):
        try:
            current = requests.get(url, headers=headers(), params={"ref": BRANCH}, timeout=25)
            if current.status_code == 200:
                current_data = current.json()
                try:
                    existing = base64.b64decode(current_data.get("content", ""), validate=False)
                except Exception:
                    existing = b""
                if existing == raw:
                    print(f"[UMN] Encrypted bridge request already exists; treating the previous write as successful.", flush=True)
                    return
                sha = current_data.get("sha", "")
            elif current.status_code == 404:
                sha = ""
            elif current.status_code in retryable:
                last_error = f"GitHub Contents lookup returned HTTP {current.status_code}"
                time.sleep(min(2 ** (attempt - 1), 20))
                continue
            else:
                fail(f"Could not inspect bridge request path (HTTP {current.status_code}).")
            body = {"message": message, "content": base64.b64encode(raw).decode(), "branch": BRANCH}
            if sha:
                body["sha"] = sha
            saved = requests.put(url, headers=headers(), json=body, timeout=30)
            if saved.status_code in (200, 201):
                return
            if saved.status_code not in retryable:
                fail(f"Could not publish encrypted bridge request (HTTP {saved.status_code}).")
            last_error = f"GitHub Contents write returned HTTP {saved.status_code}"
        except requests.RequestException as exc:
            last_error = f"{type(exc).__name__}: {str(exc)[:240]}"
        if attempt < 6:
            time.sleep(min(2 ** (attempt - 1), 20))
    fail(f"Could not publish encrypted bridge request after six retries: {last_error}.")


def delete_file(path, sha):
    r = requests.delete(f"https://api.github.com/repos/{REPO}/contents/{path}",
                        headers=headers(), json={"message": "UMN: consume encrypted state bridge response",
                                                 "sha": sha, "branch": BRANCH}, timeout=25)
    if r.status_code not in (200, 404):
        print(f"[UMN] Warning: response cleanup returned HTTP {r.status_code}.", file=sys.stderr)


def load_rsa_private(path):
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        fail("Temporary response key is not RSA.")
    return key


def encrypt_request(admin_public_pem, key_id, request_id, instance_id, action, message):
    public = serialization.load_pem_public_key(admin_public_pem)
    key = os.urandom(32)
    nonce = os.urandom(12)
    aad = f"{instance_id}|{action}|{request_id}".encode()
    ciphertext = AESGCM(key).encrypt(nonce, json.dumps(message, separators=(",", ":")).encode(), aad)
    wrapped = public.encrypt(key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                               algorithm=hashes.SHA256(), label=REQ_LABEL))
    envelope = {"schema_version": 1, "key_id": key_id, "request_id": request_id,
                "instance_id": instance_id, "action": action,
                "nonce": base64.b64encode(nonce).decode(),
                "wrapped_key": base64.b64encode(wrapped).decode(),
                "ciphertext": base64.b64encode(ciphertext).decode()}
    return json.dumps(envelope, separators=(",", ":")).encode(), key


def refresh_oidc_token():
    """Mint a fresh short-lived GitHub OIDC token while Admin is starting up."""
    url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", "").strip()
    request_token = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "").strip()
    if not url or not request_token:
        fail("GitHub Actions OIDC refresh credentials are unavailable.")
    try:
        response = requests.get(
            url,
            params={"audience": "urn:umn-tailscale-state-v1"},
            headers={"Authorization": "Bearer " + request_token,
                     "Accept": "application/json"},
            timeout=20,
        )
        if response.status_code != 200:
            fail(f"GitHub OIDC token refresh failed (HTTP {response.status_code}).")
        token = str(response.json().get("value", "")).strip()
    except requests.RequestException as exc:
        fail(f"GitHub OIDC token refresh failed ({type(exc).__name__}).")
    except (ValueError, TypeError, AttributeError):
        fail("GitHub OIDC token refresh returned an invalid response.")
    if not token or len(token) > 20000:
        fail("GitHub OIDC token refresh returned an empty or oversized token.")
    return token


def run(args):
    if not re.fullmatch(r"umn-[0-9]{5,20}", args.instance_id):
        fail("Instance ID is invalid.")
    if not str(args.repository_id).isdigit() or args.instance_id != "umn-" + str(args.repository_id):
        fail("Repository ID does not match the UMN instance ID.")
    if not re.fullmatch(r"[0-9]+", os.environ.get("GITHUB_RUN_ID", "")):
        fail("GitHub workflow run ID is unavailable.")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    if not re.fullmatch(r"[0-9]+", attempt):
        fail("GitHub workflow attempt is invalid.")

    admin_public_path = Path(args.admin_public_key)
    # Keep PEM material as bytes: cryptography serialization loaders require a buffer,
    # and hashing these exact bytes preserves the published Admin key fingerprint.
    admin_public_pem = admin_public_path.read_bytes()
    expected_key_id = os.environ.get("UMN_STATE_BRIDGE_KEY_ID", "").strip()
    actual_key_id = hashlib.sha256(admin_public_pem).hexdigest()
    if not expected_key_id or actual_key_id != expected_key_id:
        fail("Admin bridge public-key fingerprint does not match the published discovery document.")

    if args.action == "restore":
        private_path = Path(args.client_private_key)
        private = load_rsa_private(private_path)
        public_pem = Path(args.client_public_key).read_text(encoding="utf-8")
        payload = {"repository_id": str(args.repository_id),
                   "previous_device_id": args.previous_device_id or "",
                   "public_key": public_pem}
    else:
        private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        private_path = Path("runtime/umn-state-save-session.key")
        private_path.parent.mkdir(parents=True, exist_ok=True)
        private_path.write_bytes(private.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        os.chmod(private_path, 0o600)
        public_pem = private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        payload = {"repository_id": str(args.repository_id),
                   "state": Path(args.state_b64_file).read_text(encoding="ascii").strip()}

    # Always mint immediately before publishing: the shell bootstrap may have
    # spent time creating the temporary response key after its initial token request.
    oidc = refresh_oidc_token()
    request_id = f"{args.instance_id}-{os.environ['GITHUB_RUN_ID']}-{attempt}-{args.action}"
    request_path = f"{REQUEST_DIR}/{request_id}.json"
    response_path = f"{RESPONSE_DIR}/{request_id}.json"

    response_key = None

    def publish_request(current_oidc, refresh=False):
        nonlocal response_key
        message = {"request_id": request_id, "instance_id": args.instance_id,
                   "action": args.action, "oidc_token": current_oidc,
                   "response_public_key": public_pem, "response_mode": "rsa-wrapped-v3",
                   "payload": payload}
        encrypted, current_response_key = encrypt_request(
            admin_public_pem, actual_key_id, request_id, args.instance_id, args.action, message)
        verb = "refresh" if refresh else "publish"
        put_file(request_path, encrypted,
                 f"UMN: {verb} encrypted Tailscale {args.action} request {request_id}")
        # Retain the first AES key only for legacy symmetric responses.
        # New rsa-wrapped-v3 responses use a fresh AES key wrapped to public_pem.
        if response_key is None:
            response_key = current_response_key

    publish_request(oidc)
    print(f"[UMN] Encrypted {args.action} request published to GitHub; waiting for private Admin confirmation.", flush=True)

    deadline = time.time() + args.timeout
    next_oidc_refresh = time.monotonic() + 90
    while time.time() < deadline:
        response_file = get_file(response_path)
        if response_file:
            raw = base64.b64decode(response_file.get("content", ""), validate=False)
            envelope = json.loads(raw.decode("utf-8"))
            if (envelope.get("request_id") != request_id
                    or envelope.get("instance_id") != args.instance_id
                    or envelope.get("action") != args.action):
                fail("Admin bridge response identity does not match this workflow run.")
            nonce = base64.b64decode(envelope["nonce"], validate=True)
            ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
            aad = f"{args.instance_id}|{args.action}|{request_id}|response".encode()
            if "wrapped_key" in envelope:
                wrapped = base64.b64decode(envelope["wrapped_key"], validate=True)
                response_aes_key = private.decrypt(
                    wrapped, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                          algorithm=hashes.SHA256(), label=RESP_LABEL))
            else:
                response_aes_key = response_key
            result = json.loads(AESGCM(response_aes_key).decrypt(nonce, ciphertext, aad).decode())
            if not isinstance(result.get("payload"), dict) or not isinstance(result.get("status"), int):
                fail("Admin bridge returned a malformed encrypted response.")
            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            Path(args.output).write_text(json.dumps(result["payload"], separators=(",", ":")) + "\n")
            Path(args.status_file).write_text(str(result["status"]) + "\n")
            delete_file(response_path, response_file["sha"])
            if args.action == "save":
                private_path.unlink(missing_ok=True)
            if result["status"] in (200, 404):
                print(f"[UMN] Private Admin successfully processed {args.action} (HTTP {result['status']}).", flush=True)
            else:
                print(f"[UMN] Private Admin rejected {args.action} (HTTP {result['status']}); encrypted response received.", flush=True)
            return
        if time.monotonic() >= next_oidc_refresh:
            # GitHub OIDC tokens are short-lived. Admin can still be starting
            # while this request waits in the private GitHub Contents queue.
            # Refresh every 90 seconds, well before token expiry, and retain the
            # same request ID so the response remains bound to this run.
            if get_file(response_path):
                continue
            fresh_oidc = refresh_oidc_token()
            # Admin wraps the response AES key to this stable per-request RSA key;
            # response_key remains a fallback only for legacy symmetric responses.
            publish_request(fresh_oidc, refresh=True)
            next_oidc_refresh = time.monotonic() + 90
            print("[UMN] Refreshed short-lived GitHub OIDC authorization while awaiting Admin.", flush=True)
        time.sleep(5)
    fail(f"Private Admin did not answer the encrypted {args.action} request within {args.timeout} seconds; no replacement device was created.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("restore", "save"))
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--repository-id", required=True)
    parser.add_argument("--admin-public-key", default="runtime/umn-state-bridge-public.pem")
    parser.add_argument("--client-private-key")
    parser.add_argument("--client-public-key")
    parser.add_argument("--previous-device-id", default="")
    parser.add_argument("--state-b64-file")
    parser.add_argument("--output", required=True)
    parser.add_argument("--status-file", required=True)
    parser.add_argument("--timeout", type=int, default=360)
    args = parser.parse_args()
    if args.action == "restore" and not all((args.client_private_key, args.client_public_key)):
        fail("Restore requires the temporary RSA response key pair.")
    if args.action == "save" and not args.state_b64_file:
        fail("Save requires the root-readable base64 Tailscale state snapshot.")
    run(args)


if __name__ == "__main__":
    main()
