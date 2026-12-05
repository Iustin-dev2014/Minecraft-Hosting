#!/usr/bin/env python3
"""Fetch and verify the latest signed UMN Hosting app release before dashboard start."""
import hashlib
import io
import json
import os
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

BASE = Path(__file__).resolve().parents[2]
RUNTIME = BASE / "runtime"
STATE_PATH = RUNTIME / "update-state.json"
BACKUP_PATH = BASE / "app.py.v2-backup"
CURRENT_VERSION = "beta_v2.2"
MARKER = ".umn-update-package"
VERSION_RE = re.compile(r"^(?:(alpha|beta)_)?v(\d+)\.(\d+)(?:\.(\d+))?$")


def version_tuple(value):
    match = VERSION_RE.fullmatch(str(value or ""))
    if not match:
        raise ValueError("Invalid UMN release version.")
    channel, major, minor, patch = match.groups()
    channel_rank = {"alpha": 0, "beta": 1, None: 2}[channel]
    return (int(major), int(minor), int(patch or 0), channel_rank)


def installed_version():
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}
    value = state.get("installed_version") or state.get("version")
    if state.get("stage") == "installed" and value:
        try:
            version_tuple(value)
            return str(value)
        except ValueError:
            pass
    return CURRENT_VERSION


def mark_builtin(message):
    write_state({
        "stage": "installed", "phase": 0, "phase_percent": 100, "percent": 100,
        "version": CURRENT_VERSION, "installed_version": CURRENT_VERSION,
        "package_verified": False, "message": message,
    })


def write_state(value):
    RUNTIME.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, STATE_PATH)


def verify_and_extract(raw, release, public_pem):
    if hashlib.sha256(raw).hexdigest() != release.get("sha256"):
        raise ValueError("Release ZIP SHA-256 does not match Admin metadata.")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        names = set()
        total = 0
        for entry in entries:
            name = entry.filename
            path = PurePosixPath(name)
            mode = (entry.external_attr >> 16) & 0xFFFF
            if (not name or path.is_absolute() or "\\" in name
                    or any(part in ("", ".", "..") for part in path.parts)
                    or re.match(r"^[A-Za-z]:", name) or stat.S_ISLNK(mode)):
                raise ValueError("Update ZIP contains an unsafe path or symlink.")
            if name in names:
                raise ValueError("Update ZIP contains duplicate paths.")
            names.add(name)
            total += entry.file_size
            if total > 64 * 1024 * 1024:
                raise ValueError("Update ZIP exceeds the allowed expanded size.")
        if MARKER not in names or archive.read(MARKER) != b"UMN-V2-UPDATE\n":
            raise ValueError("UMN update marker is missing or invalid.")
        envelope = json.loads(archive.read("manifest.json"))
        manifest = envelope["manifest"]
        signature = bytes.fromhex(envelope["signature"])
        if manifest.get("version") != release.get("version"):
            raise ValueError("Signed release version does not match Admin metadata.")
        canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        public = serialization.load_pem_public_key(public_pem.encode())
        public.verify(signature, canonical, padding.PKCS1v15(), hashes.SHA256())
        expected = manifest.get("files")
        if not isinstance(expected, dict) or set(expected) != {"payload/app.py"}:
            raise ValueError("Only a signed payload/app.py release is accepted.")
        content = archive.read("payload/app.py")
        actual = {"payload/app.py": hashlib.sha256(content).hexdigest()}
        if actual != expected or len(content) > 8 * 1024 * 1024:
            raise ValueError("Payload SHA-256 inventory or size is invalid.")
        source = content.decode("utf-8")
        compile(source, "app.py", "exec")
        # Reject incomplete signed apps before replacing the running dashboard.
        if not re.search(rb"if\s+__name__\s*==\s*['\"]__main__['\"]\s*:", content):
            raise ValueError("Signed app.py is missing its __main__ dashboard startup entrypoint.")
        run_call = re.search(rb"app\.run\s*\((.*?)\)", content, re.S)
        if not run_call:
            raise ValueError("Signed app.py does not start the Flask dashboard with app.run().")
        run_args = run_call.group(1)
        if (not re.search(rb"host\s*=\s*['\"]127\.0\.0\.1['\"]", run_args)
                or not re.search(rb"port\s*=\s*8080\b", run_args)):
            raise ValueError("Signed app.py must bind its dashboard to 127.0.0.1:8080.")
        return content, manifest


def main():
    admin_ip = os.environ.get("UMN_ADMIN_TAILSCALE_IP", "").strip()
    instance_id = os.environ.get("UMN_INSTANCE_ID", "").strip()
    if not re.fullmatch(r"100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.(?:[0-9]{1,3})\.(?:[0-9]{1,3})", admin_ip):
        message = "Private Admin endpoint unavailable; built-in V-2.2 app is active."
        mark_builtin(message)
        print("[UMN UPDATE] " + message)
        return
    if not re.fullmatch(r"umn-[0-9]{5,20}", instance_id):
        raise SystemExit("UMN instance identity is invalid.")
    feed_url = f"http://{admin_ip}:8787/api/v1/updates/latest/{instance_id}"
    try:
        feed_response = requests.get(feed_url, timeout=15)
        feed_response.raise_for_status()
        feed = feed_response.json()
    except Exception as exc:
        message = f"Admin release feed unavailable ({type(exc).__name__}); built-in V-2.2 app is active."
        mark_builtin(message)
        print("[UMN UPDATE] " + message)
        return
    release = feed.get("latest")
    if not release:
        message = "No signed release is published; built-in V-2.2 app is active."
        mark_builtin(message)
        print("[UMN UPDATE] " + message)
        return
    version = str(release.get("version", ""))
    current_version = installed_version()
    if version_tuple(version) < version_tuple(current_version):
        raise SystemExit(
            f"[UMN UPDATE] Admin release feed is older than the recorded installed version "
            f"({version} < {current_version}); refusing an automatic downgrade."
        )
    if version_tuple(version) <= version_tuple(CURRENT_VERSION):
        message = f"Latest signed release {version} is not newer than the built-in {CURRENT_VERSION}; built-in app is active."
        mark_builtin(message)
        print("[UMN UPDATE] " + message)
        return
    download_url = f"http://{admin_ip}:8787/api/v1/updates/{version}/download/{instance_id}"
    try:
        response = requests.get(download_url, timeout=60)
        response.raise_for_status()
        source, manifest = verify_and_extract(response.content, release, feed["public_key"])
    except Exception as exc:
        # A bad or incomplete signed release must never take down the Hosting
        # session. Keep the known-good built-in app and expose the exact reason.
        message = (
            f"Signed release {version} was rejected or unavailable "
            f"({type(exc).__name__}: {exc}); built-in {CURRENT_VERSION} remains active."
        )
        mark_builtin(message)
        print("[UMN UPDATE] " + message)
        return
    target = BASE / "app.py"
    source_hash = hashlib.sha256(source).hexdigest()
    current_hash = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else ""
    if current_hash == source_hash:
        state = {
            "stage": "installed", "phase": 3, "phase_percent": 100, "percent": 100,
            "version": version, "installed_version": version,
            "target_app_sha256": source_hash, "installed_app_sha256": source_hash,
            "package_verified": False, "title": manifest.get("title", ""),
            "description": manifest.get("description", ""), "sha256": release.get("sha256"),
            "message": f"Signed release {version} is already the exact app.py running in this workflow.",
        }
        write_state(state)
        print(f"[UMN UPDATE] Signed release {version} already matches the current app.py; no replacement was needed.")
        return
    # Refresh the rollback copy on EVERY replacement. A stale backup from an
    # interrupted older run must never become the rollback target for this one.
    if target.is_file():
        backup_tmp = BASE / "app.py.v2-backup.tmp"
        backup_tmp.write_bytes(target.read_bytes())
        os.replace(backup_tmp, BACKUP_PATH)
    temporary = BASE / "app.py.bootstrap-tmp"
    temporary.write_bytes(source)
    os.replace(temporary, target)
    state = {
        "stage": "restarting", "phase": 3, "phase_percent": 99, "percent": 99,
        "version": version, "installed_version": current_version,
        "target_app_sha256": hashlib.sha256(source).hexdigest(),
        "package_verified": False, "title": manifest.get("title", ""),
        "description": manifest.get("description", ""),
        "sha256": release.get("sha256"),
        "message": f"Signed release {version} staged. Waiting for supervisor startup and integrity verification.",
    }
    write_state(state)
    print(f"[UMN UPDATE] Verified and loaded signed Hosting release {version}.")


if __name__ == "__main__":
    main()
