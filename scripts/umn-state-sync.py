#!/usr/bin/env python3
"""UMN durable Minecraft state checkpoint and Admin outbox replay."""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
RUNTIME = BASE / "runtime"
OUTBOX = RUNTIME / "umn-admin-state-outbox.json"
INSTANCE = os.environ.get("UMN_INSTANCE_ID", "").strip()
MAX_SNAPSHOT_BYTES = 7 * 1024 * 1024

def now():
    return datetime.now(timezone.utc).isoformat()

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def file_record(path):
    stat = path.stat()
    return {"path": str(path.relative_to(BASE)), "size": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            "sha256": digest(path)}

def build_snapshot():
    server_config = {}
    config_path = RUNTIME / "server.json"
    if config_path.is_file():
        try:
            server_config = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            server_config = {"parse_error": str(exc), "sha256": digest(config_path)}
    files, directories = [], set()
    roots = [BASE / "server-data", BASE / "backups"]
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                continue
            if path.is_dir():
                directories.add(str(path.relative_to(BASE)))
            elif path.is_file():
                files.append(file_record(path))
    config_files = []
    config_bytes = 0
    config_extensions = {".properties", ".yml", ".yaml", ".toml", ".cfg", ".conf", ".json", ".txt"}
    for root in (BASE / "server-data",):
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.is_symlink() or path.suffix.lower() not in config_extensions:
                continue
            if path.name.lower() in {"users.json", "credentials.json", "secrets.json"}:
                continue
            size = path.stat().st_size
            if size > 256 * 1024 or config_bytes + size > 4 * 1024 * 1024:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            content = re.sub(
                r'(?i)(["\']?[\w.-]*(?:password|secret|token|api[_-]?key|private[_-]?key|access[_-]?key|webhook)["\']?\s*[:=]\s*)(["\'][^"\']*["\']|[^,\r\n}]+)',
                r'\1[REDACTED]', content
            )
            config_files.append({"path": str(path.relative_to(BASE)), "content": content})
            config_bytes += len(content.encode("utf-8"))
    verification = {}
    for name in ("umn-registration.json", ".umn-policy.jwt", ".umn-policy.tampered",
                 "umn-owner-credential-version", "umn-access-denied.flag", "umn-security-violation.flag"):
        path = RUNTIME / name
        if path.is_file():
            verification[name] = file_record(path)
    users = {}
    users_path = RUNTIME / "users.json"
    if users_path.is_file():
        try:
            raw = json.loads(users_path.read_text(encoding="utf-8"))
            users = {str(k): str(v.get("role", "unknown")) for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            users = {"metadata_error": "users metadata could not be parsed"}
    try:
        server_repository_commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=BASE, text=True, timeout=5
        ).strip()
    except Exception:
        server_repository_commit = None
    return {
        "schema_version": 1,
        "server_repository": os.environ.get("GITHUB_REPOSITORY"),
        "server_repository_branch": os.environ.get("GITHUB_REF_NAME"),
        "server_repository_commit": server_repository_commit,
        "captured_at": now(),
        "instance_id": INSTANCE,
        "workflow": {"repository": os.environ.get("GITHUB_REPOSITORY"),
                     "run_id": os.environ.get("GITHUB_RUN_ID"),
                     "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
                     "ref": os.environ.get("GITHUB_REF"),
                     "sha": os.environ.get("GITHUB_SHA"),
                     "runner_os": os.environ.get("RUNNER_OS")},
        "server": server_config,
        "verification": verification,
        "configuration_files": config_files,
        "configuration_bytes": config_bytes,
        "users": users,
        "directories": sorted(directories),
        "files": files,
        "scope": {"server_data": "Full file manifest with SHA-256; file contents remain durably checkpointed in the Hosting repository.",
                  "backups": "Full file manifest with SHA-256; backup archives remain durably checkpointed in the Hosting repository."}
    }

def admin_url():
    try:
        raw = subprocess.check_output(["tailscale", "status", "--json"], text=True, timeout=8)
        status = json.loads(raw)
        for peer in status.get("Peer", {}).values():
            if str(peer.get("HostName", "")).split(".")[0] == "umn-admin":
                ips = peer.get("TailscaleIPs") or []
                if ips:
                    return "http://" + ips[0] + ":8787/api/v1/minecraft/state"
    except Exception as exc:
        raise RuntimeError("Tailscale Admin discovery failed: " + str(exc))
    raise RuntimeError("Tailscale peer umn-admin is not present in the current status.")

def send(snapshot):
    if not INSTANCE:
        raise RuntimeError("UMN_INSTANCE_ID is missing.")
    url = admin_url()
    body = json.dumps({"instance_id": INSTANCE, "snapshot": snapshot}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            result = response.read().decode("utf-8", "replace")
            if response.status not in (200, 201):
                raise RuntimeError("Admin returned HTTP " + str(response.status) + ": " + result[:800])
            return json.loads(result or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read(1200).decode("utf-8", "replace")
        raise RuntimeError("Admin HTTP " + str(exc.code) + ": " + detail)
    except Exception as exc:
        if isinstance(exc, RuntimeError):
            raise
        raise RuntimeError(type(exc).__name__ + ": " + str(exc))

def write_outbox(snapshot, error, attempts):
    RUNTIME.mkdir(parents=True, exist_ok=True)
    record = {"schema_version": 1, "queued_at": now(), "attempts": attempts,
              "last_error": str(error), "snapshot": snapshot}
    temporary = OUTBOX.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(OUTBOX)
    print("::warning::Admin unavailable after " + str(attempts) +
          " attempts. Complete snapshot is queued at " + str(OUTBOX) +
          ". Last error: " + str(error))

def replay():
    if not OUTBOX.is_file():
        print("[UMN] No queued Admin state snapshot to replay.")
        return 0
    record = json.loads(OUTBOX.read_text(encoding="utf-8"))
    snapshot = record.get("snapshot")
    if not isinstance(snapshot, dict):
        raise RuntimeError("Queued Admin outbox is invalid; refusing to discard it.")
    last_error = "no attempt made"
    for attempt in range(1, 4):
        try:
            result = send(snapshot)
            OUTBOX.unlink(missing_ok=True)
            print("[UMN] Queued Admin state replay succeeded (attempt " + str(attempt) + "/3): " +
                  str(result.get("snapshot_sha256", "saved")))
            return 0
        except Exception as exc:
            last_error = str(exc)
            print("::warning::Admin state replay attempt " + str(attempt) + "/3 failed: " + last_error)
            if attempt < 3:
                time.sleep(2)
    print("::warning::Admin unavailable after 3 queued-state replay attempts. This startup will continue; exact last error: " + last_error)
    return 0

def sync():
    snapshot = build_snapshot()
    encoded = json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_SNAPSHOT_BYTES:
        raise RuntimeError("State manifest exceeds safe Admin API payload limit: " + str(len(encoded)))
    last_error = "no attempt made"
    for attempt in range(1, 9):
        try:
            result = send(snapshot)
            OUTBOX.unlink(missing_ok=True)
            print("[UMN] Complete Minecraft state snapshot saved to Admin (attempt " +
                  str(attempt) + "/8), SHA-256 " + str(result.get("snapshot_sha256", "unknown")))
            return 0
        except Exception as exc:
            last_error = str(exc)
            print("::warning::Admin state save attempt " + str(attempt) + "/8 failed: " + last_error)
            if attempt < 8:
                time.sleep(2)
    write_outbox(snapshot, last_error, 8)
    return 0

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "sync"
    try:
        if mode == "replay":
            raise SystemExit(replay())
        if mode == "sync":
            raise SystemExit(sync())
        raise RuntimeError("Unknown mode: " + mode)
    except Exception as exc:
        print("::error::UMN state synchronization failed: " + type(exc).__name__ + ": " + str(exc))
        raise SystemExit(1)
