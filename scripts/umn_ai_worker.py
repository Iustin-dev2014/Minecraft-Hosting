#!/usr/bin/env python3
"""UMN Distributed AI worker heartbeat and lease client.

The inference server is bound to the runner's private Tailscale IPv4 address and
protected by a per-run API key. This process renews the short Admin-side lease.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil
import requests

STOP = False


def stop(_signum, _frame):
    global STOP
    STOP = True


def gpu_details() -> tuple[str, str]:
    backend = os.environ.get("UMN_AI_GPU_BACKEND", "none").strip().lower()
    name = os.environ.get("UMN_AI_GPU_NAME", "").strip()
    if backend not in {"none", "cuda", "rocm", "vulkan", "sycl"}:
        backend = "none"
    if not name and backend == "cuda" and shutil_which("nvidia-smi"):
        try:
            name = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                text=True, timeout=5,
            ).splitlines()[0].strip()
        except Exception:
            pass
    return backend, name[:120]


def shutil_which(command: str) -> str | None:
    import shutil
    return shutil.which(command)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--admin-ip", required=True)
    parser.add_argument("--tailscale-ip", required=True)
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--model", default="qwen3:4b")
    parser.add_argument("--port", type=int, default=11435)
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--runner-cpu-budget-percent", type=int, default=50)
    parser.add_argument("--model-cpu-budget-percent", type=int, default=25)
    args = parser.parse_args()

    token_path = Path(args.token_file)
    token = token_path.read_text(encoding="utf-8").strip()
    if len(token) < 40:
        raise SystemExit("UMN worker API key file is missing or invalid.")
    if not args.admin_ip.startswith("100.") or not args.tailscale_ip.startswith("100."):
        raise SystemExit("UMN distributed worker requires private Tailscale IPv4 addresses.")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    admin_url = "http://" + args.admin_ip + ":8787/api/v1/ai/worker/register/" + args.instance_id
    local_health = "http://" + args.tailscale_ip + ":" + str(args.port) + "/health"
    session = requests.Session()
    session.trust_env = False
    gpu_backend, gpu_name = gpu_details()
    cpu_cores = psutil.cpu_count(logical=True) or os.cpu_count() or 1
    print("[UMN AI Worker] Heartbeat started; runner AI budget=" + str(args.runner_cpu_budget_percent) + "% total; this model budget=" + str(args.model_cpu_budget_percent) + "%; model=" + args.model + "; GPU backend=" + gpu_backend, flush=True)

    # Prime psutil once; later non-blocking samples add no 100 ms delay per heartbeat.
    psutil.cpu_percent(interval=None)
    try:
        while not STOP:
            try:
                health = session.get(local_health, timeout=(1, 3))
                if health.ok:
                    memory = psutil.virtual_memory()
                    payload = {
                        "state": "online",
                        "worker_token": token,
                        "model": args.model,
                        "port": args.port,
                        "cpu_cores": cpu_cores,
                        "cpu_percent": round(psutil.cpu_percent(interval=None), 2),
                        "memory_available_mb": int(memory.available / (1024 * 1024)),
                        "gpu_backend": gpu_backend,
                        "gpu_name": gpu_name,
                    }
                    response = session.post(admin_url, json=payload, timeout=(3, 8))
                    data = response.json()
                    if response.ok and data.get("ok") is True:
                        print("[UMN AI Worker] Admin lease renewed; GPU=" + str(data.get("gpu_backend", "none")), flush=True)
                    else:
                        print("[UMN AI Worker] Admin registration deferred: HTTP " + str(response.status_code), flush=True)
                else:
                    print("[UMN AI Worker] Inference server is not ready: HTTP " + str(health.status_code), flush=True)
            except Exception as exc:
                print("[UMN AI Worker] Heartbeat deferred: " + type(exc).__name__ + ": " + str(exc)[:180], flush=True)
            for _ in range(max(1, args.interval)):
                if STOP:
                    break
                time.sleep(1)
    finally:
        try:
            session.post(admin_url, json={"state": "offline", "worker_token": token,
                                         "model": args.model, "port": args.port},
                         timeout=(2, 4))
        except Exception:
            pass
        session.close()
        print("[UMN AI Worker] Heartbeat stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
