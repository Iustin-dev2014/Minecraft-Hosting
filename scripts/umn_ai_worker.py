#!/usr/bin/env python3
"""Temporary, low-priority Ollama worker for an active UMN Hosting runner.

The worker advertises capacity only while its Ollama endpoint is reachable and
CPU/RAM headroom remains. Admin expires the heartbeat automatically after 90s.
"""
from __future__ import annotations

import ipaddress
import json
import os
import subprocess
import time

import psutil
import requests


INSTANCE_ID = str(os.environ.get("UMN_INSTANCE_ID", "")).strip()
ADMIN_IP = str(os.environ.get("UMN_ADMIN_TAILSCALE_IP", "")).strip()
MODEL = str(os.environ.get("UMN_AI_WORKER_MODEL", "qwen3:4b")).strip()
INTERVAL = max(15, min(60, int(os.environ.get("UMN_AI_WORKER_HEARTBEAT_SECONDS", "25"))))


def worker_cpu_threads(logical_cores: int) -> int:
    """Reserve at most half of the runner's logical CPU capacity for Ollama."""
    return max(1, min(32, int(logical_cores) // 2))


def tailscale_ip() -> str:
    configured = str(os.environ.get("UMN_HOST_TAILSCALE_IP", "")).strip()
    if configured:
        return configured
    try:
        result = subprocess.run(["tailscale", "ip", "-4"], capture_output=True,
                                text=True, timeout=5, check=True)
        return result.stdout.strip().splitlines()[0]
    except Exception:
        return ""


def main() -> int:
    try:
        admin = ipaddress.ip_address(ADMIN_IP)
        if admin not in ipaddress.ip_network("100.64.0.0/10"):
            raise ValueError("Admin endpoint must be a private Tailscale IPv4 address.")
        if not INSTANCE_ID or not MODEL:
            raise ValueError("UMN instance identity or AI worker model is missing.")
    except ValueError as exc:
        print("[UMN AI worker] Disabled: " + str(exc), flush=True)
        return 2

    host_ip = tailscale_ip()
    try:
        host = ipaddress.ip_address(host_ip)
        if host not in ipaddress.ip_network("100.64.0.0/10"):
            raise ValueError("Hosting runner has no valid Tailscale IPv4 address.")
    except ValueError as exc:
        print("[UMN AI worker] Disabled: " + str(exc), flush=True)
        return 2

    try:
        os.nice(10)
    except (AttributeError, OSError):
        pass

    endpoint = "http://" + host_ip + ":11434"
    registration = "http://" + ADMIN_IP + ":8787/api/v1/ai/worker/register/" + INSTANCE_ID
    print("[UMN AI worker] Ollama worker started on private Tailscale address " + host_ip, flush=True)

    while True:
        cpu = psutil.cpu_percent(interval=1)
        available_mb = int(psutil.virtual_memory().available / (1024 * 1024))
        api_ready = False
        try:
            response = requests.get(endpoint + "/api/version", timeout=(2, 3))
            api_ready = response.ok
        except requests.RequestException:
            pass
        capacity = bool(api_ready and cpu < 82 and available_mb >= 2800)
        payload = {
            "model": MODEL,
            "cpu_cores": psutil.cpu_count(logical=True) or 1,
            "ai_cpu_threads": worker_cpu_threads(psutil.cpu_count(logical=True) or 1),
            "cpu_budget_percent": 50,
            "minecraft_priority": True,
            "cpu_percent": round(cpu, 1),
            "memory_available_mb": available_mb,
            "capacity": capacity,
        }
        try:
            response = requests.post(registration, json=payload,
                                     headers={"Accept": "application/json"},
                                     timeout=(4, 8))
            if not response.ok:
                print("[UMN AI worker] Admin heartbeat rejected: HTTP " + str(response.status_code), flush=True)
            else:
                print("[UMN AI worker] heartbeat ok; capacity=" + str(capacity) +
                      "; cpu=" + str(round(cpu, 1)) + "%; available RAM=" +
                      str(available_mb) + " MB", flush=True)
        except requests.RequestException as exc:
            print("[UMN AI worker] Admin heartbeat delayed: " + type(exc).__name__, flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    raise SystemExit(main())
