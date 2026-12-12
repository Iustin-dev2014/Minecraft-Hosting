#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="${GITHUB_WORKSPACE:-$(pwd)}"
cd "$ROOT"
mkdir -p logs runtime .umn-ai-models
exec > >(tee -a logs/umn-ai-worker-setup.log) 2>&1
worker_unavailable() {
  echo "::warning::UMN Distributed AI worker could not start; Admin's local llama.cpp remains the automatic fallback."
  exit 0
}
trap 'worker_unavailable' ERR

ADMIN_IP="${UMN_ADMIN_TAILSCALE_IP:-}"
INSTANCE_ID="${UMN_INSTANCE_ID:-}"
TAILSCALE_IP="$(tailscale ip -4 | head -n 1)"
if [[ ! "$ADMIN_IP" =~ ^100\. ]] || [[ ! "$TAILSCALE_IP" =~ ^100\. ]] || [[ ! "$INSTANCE_ID" =~ ^umn-[A-Za-z0-9-]+$ ]]; then
  echo "[UMN AI Worker] Missing private Admin/runner identity; keeping central Admin inference."
  exit 0
fi

GPU_BACKEND="none"
GPU_NAME=""
GPU_DETECTED=false
GPU_ACTIVE=false
GPU_DETAIL="No supported GPU device is visible to this Hosting runner."
GGML_CUDA=OFF
GGML_HIP=OFF
GGML_SYCL=OFF
GGML_VULKAN=OFF
GPU_LAYERS=0
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  GPU_DETECTED=true
  GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1 || true)"
  if command -v nvcc >/dev/null 2>&1; then
    GPU_BACKEND="cuda"; GGML_CUDA=ON; GPU_LAYERS=99
    GPU_DETAIL="NVIDIA GPU detected; CUDA build backend is available."
  else
    GPU_DETAIL="NVIDIA GPU detected ($GPU_NAME), but nvcc is unavailable; CPU fallback selected."
  fi
elif command -v rocminfo >/dev/null 2>&1 && rocminfo 2>/dev/null | grep -q 'gfx'; then
  GPU_DETECTED=true
  GPU_NAME="$(rocminfo 2>/dev/null | awk -F: '/Name:.*gfx/{gsub(/^[[:space:]]+/, "", $2); print $2; exit}')"
  if command -v hipcc >/dev/null 2>&1; then
    GPU_BACKEND="rocm"; GGML_HIP=ON; GPU_LAYERS=99
    GPU_DETAIL="AMD GPU detected; ROCm build backend is available."
  else
    GPU_DETAIL="AMD GPU detected ($GPU_NAME), but hipcc is unavailable; CPU fallback selected."
  fi
elif command -v sycl-ls >/dev/null 2>&1 && sycl-ls 2>/dev/null | grep -qi 'gpu'; then
  GPU_DETECTED=true
  GPU_NAME="$(sycl-ls 2>/dev/null | grep -i 'gpu' | head -n 1)"
  if command -v icx >/dev/null 2>&1; then
    GPU_BACKEND="sycl"; GGML_SYCL=ON; GPU_LAYERS=99
    GPU_DETAIL="SYCL GPU detected; oneAPI build backend is available."
  else
    GPU_DETAIL="SYCL GPU detected ($GPU_NAME), but icx is unavailable; CPU fallback selected."
  fi
elif command -v vulkaninfo >/dev/null 2>&1; then
  VULKAN_SUMMARY="$(vulkaninfo --summary 2>/dev/null || true)"
  if grep -Eq 'deviceType[[:space:]]*=[[:space:]]*PHYSICAL_DEVICE_TYPE_(DISCRETE|INTEGRATED)_GPU' <<< "$VULKAN_SUMMARY"; then
    GPU_DETECTED=true
    GPU_NAME="$(awk -F= '/deviceName/{gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit}' <<< "$VULKAN_SUMMARY")"
    if command -v glslc >/dev/null 2>&1; then
      GPU_BACKEND="vulkan"; GGML_VULKAN=ON; GPU_LAYERS=99
      GPU_DETAIL="Vulkan GPU detected; Vulkan build backend is available."
    else
      GPU_DETAIL="Vulkan GPU detected ($GPU_NAME), but glslc is unavailable; CPU fallback selected."
    fi
  fi
fi
if [[ "$GPU_DETECTED" == "true" ]]; then
  echo "[UMN AI Worker GPU] DETECTED: device=${GPU_NAME:-unknown}; backend=$GPU_BACKEND; $GPU_DETAIL"
else
  echo "[UMN AI Worker GPU] NOT DETECTED: no supported GPU hardware is visible; CPU mode selected."
fi

BUILD_MARKER=".umn-llama.cpp/build/umn-gpu-backend.txt"
if [[ ! -x .umn-llama.cpp/build/bin/llama-server ]] || [[ ! -f "$BUILD_MARKER" ]] || [[ "$(cat "$BUILD_MARKER" 2>/dev/null || true)" != "$GPU_BACKEND" ]]; then
  if [[ ! -d .umn-llama.cpp/.git ]]; then
    rm -rf .umn-llama.cpp
    git clone --depth 1 https://github.com/ggml-org/llama.cpp.git .umn-llama.cpp
  fi
  BUILD_JOBS="$(nproc)"
  [[ "$BUILD_JOBS" -le 4 ]] || BUILD_JOBS=4
  configure_llama() {
    cmake -S .umn-llama.cpp -B .umn-llama.cpp/build \
      -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=ON -DGGML_OPENMP=ON \
      -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=OpenBLAS \
      -DGGML_CUDA="$GGML_CUDA" -DGGML_VULKAN="$GGML_VULKAN" \
      -DGGML_HIP="$GGML_HIP" -DGGML_SYCL="$GGML_SYCL" -DGGML_METAL=OFF -DLLAMA_BUILD_SERVER=ON
  }
  build_llama() {
    cmake --build .umn-llama.cpp/build --config Release -j "$BUILD_JOBS" --target llama-server
  }
  if ! configure_llama || ! build_llama; then
    if [[ "$GPU_BACKEND" != "none" ]]; then
      echo "::warning::GPU llama.cpp build failed; rebuilding a CPU-only worker."
      GPU_BACKEND="none"
      GGML_CUDA=OFF
      GGML_HIP=OFF
      GGML_SYCL=OFF
      GGML_VULKAN=OFF
      GPU_LAYERS=0
      GPU_ACTIVE=false
      GPU_DETAIL="GPU detected ($GPU_NAME), but the llama.cpp GPU build failed; CPU fallback is selected."
      rm -rf .umn-llama.cpp/build
      configure_llama
      build_llama
    else
      echo "::warning::CPU llama.cpp build failed; Admin remains the fallback."
      exit 1
    fi
  fi
  printf '%s\n' "$GPU_BACKEND" > "$BUILD_MARKER"
else
  echo "[UMN AI Worker] Reusing cached llama.cpp build for $GPU_BACKEND."
fi
sudo install -m 0755 .umn-llama.cpp/build/bin/llama-server /usr/local/bin/llama-server

MODEL_FILE="$ROOT/.umn-ai-models/Qwen3-4B-Q4_K_M.gguf"
if [[ ! -s "$MODEL_FILE" ]]; then
  echo "[UMN AI Worker] Downloading Qwen3-4B Q4_K_M model into the runner cache."
  curl -fL --retry 5 --retry-all-errors --connect-timeout 15 \
    "https://huggingface.co/ggml-org/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf?download=true" \
    -o "$MODEL_FILE"
fi
test -s "$MODEL_FILE"

# Remove any draft artifact restored from an older runner cache; only Qwen3-4B is used.
rm -f "$ROOT/.umn-ai-models/Qwen3-0.6B-Q4_K_M.gguf"

CORES="$(nproc)"
THREADS="$(( (CORES * 50 + 99) / 100 ))"
[[ "$THREADS" -ge 1 ]] || THREADS=1
CPU_QUOTA="$((CORES * 50))"
TOKEN_FILE="$ROOT/runtime/umn-ai-worker-api-key.txt"
python3 - "$TOKEN_FILE" <<'PY'
import os,secrets,sys
from pathlib import Path
p=Path(sys.argv[1])
if not p.exists() or len(p.read_text(encoding="utf-8").strip()) < 40:
    p.write_text(secrets.token_urlsafe(48)+"\n",encoding="ascii")
os.chmod(p,0o600)
PY
chmod 600 "$TOKEN_FILE"

BASE_ARGS=(
  --model "$MODEL_FILE" --alias qwen3:4b
  --host "$TAILSCALE_IP" --port 11435
  --ctx-size 8192 --threads "$THREADS" --threads-batch "$THREADS"
  --batch-size 2048 --ubatch-size 1024 --parallel 1
  --cache-prompt --cache-reuse 256 --sse-ping-interval 2 --perf
  --n-gpu-layers "$GPU_LAYERS" --jinja --reasoning off
  --cache-type-k q8_0 --cache-type-v q8_0 --metrics
  --api-key-file "$TOKEN_FILE"
)
LLAMA_HELP="$(/usr/local/bin/llama-server --help 2>&1 || true)"
FLASH_ARGS=()
if grep -q -- '--flash-attn' <<< "$LLAMA_HELP"; then FLASH_ARGS=(--flash-attn on); fi
start_worker_server() {
  sudo systemctl stop umn-ai-worker.service >/dev/null 2>&1 || true
  sudo systemd-run --unit=umn-ai-worker --property="CPUQuota=$CPU_QUOTA%" \
    --property=Nice=0 --property=CPUWeight=1000 \
    --property="StandardOutput=append:$ROOT/logs/umn-ai-worker.log" \
    --property="StandardError=append:$ROOT/logs/umn-ai-worker.log" \
    --setenv="OMP_NUM_THREADS=$THREADS" --setenv="OPENBLAS_NUM_THREADS=$THREADS" \
    /usr/local/bin/llama-server "${BASE_ARGS[@]}" "$@"
  for attempt in $(seq 1 90); do
    if curl -fsS "http://$TAILSCALE_IP:11435/health" >/dev/null 2>&1; then return 0; fi
    if ! sudo systemctl is-active --quiet umn-ai-worker.service; then break; fi
    sleep 2
  done
  sudo systemctl status umn-ai-worker.service --no-pager -l || true
  tail -n 80 logs/umn-ai-worker.log || true
  sudo systemctl stop umn-ai-worker.service >/dev/null 2>&1 || true
  return 1
}

echo "[UMN AI Worker] Starting single-model Qwen3-4B worker with CPU quota=$CPU_QUOTA% ($THREADS threads); draft model/speculative decoding disabled."
if ! start_worker_server "${FLASH_ARGS[@]}"; then
  echo "::warning::Optimized Qwen3-4B worker startup failed; retrying without Flash Attention."
  if ! start_worker_server; then
    if [[ "$GPU_BACKEND" != "none" ]]; then
      echo "::warning::GPU runtime failed; retrying Qwen3-4B on CPU with the same 50% CPU quota."
      GPU_BACKEND="none"
      GPU_LAYERS=0
      GPU_DETAIL="GPU detected ($GPU_NAME), but llama.cpp GPU startup failed; CPU fallback is active."
      for index in "${!BASE_ARGS[@]}"; do
        if [[ "${BASE_ARGS[$index]}" == "--n-gpu-layers" ]]; then
          BASE_ARGS[$((index + 1))]="0"
          break
        fi
      done
      if ! start_worker_server; then
        echo "::error::Qwen3-4B worker could not start on GPU or CPU."
        exit 1
      fi
    else
      echo "::error::Qwen3-4B worker could not start."
      exit 1
    fi
  fi
fi

GPU_OFFLOAD_LINE="$(grep -Eio 'offloaded [1-9][0-9]*/[0-9]+ layers to GPU' logs/umn-ai-worker.log 2>/dev/null | tail -n 1 || true)"
if [[ "$GPU_BACKEND" != "none" && "$GPU_LAYERS" -gt 0 && -n "$GPU_OFFLOAD_LINE" ]]; then
  GPU_ACTIVE=true
  GPU_DETAIL="GPU detected and llama.cpp confirmed offload: $GPU_OFFLOAD_LINE."
else
  GPU_ACTIVE=false
  GPU_LAYERS=0
  if [[ "$GPU_DETECTED" == "true" ]]; then
    GPU_DETAIL="GPU detected ($GPU_NAME), but no successful llama.cpp GPU layer offload was confirmed; inference is running on CPU."
    GPU_BACKEND="none"
  else
    GPU_DETAIL="No supported GPU device detected; inference is running on CPU."
  fi
fi
if [[ "$GPU_ACTIVE" == "true" ]]; then
  echo "[UMN AI Worker GPU] ACTIVE: device=$GPU_NAME; backend=$GPU_BACKEND; $GPU_OFFLOAD_LINE"
elif [[ "$GPU_DETECTED" == "true" ]]; then
  echo "[UMN AI Worker GPU] DETECTED BUT NOT USED: device=$GPU_NAME; CPU fallback active. $GPU_DETAIL"
else
  echo "[UMN AI Worker GPU] NOT DETECTED: CPU inference active."
fi

{
  echo "UMN_AI_GPU_BACKEND=$GPU_BACKEND"
  echo "UMN_AI_GPU_NAME=$GPU_NAME"
  echo "UMN_AI_GPU_DETECTED=$GPU_DETECTED"
  echo "UMN_AI_GPU_ACTIVE=$GPU_ACTIVE"
  echo "UMN_AI_GPU_DETAIL=$GPU_DETAIL"
  echo "UMN_AI_DISTRIBUTED_WORKER=true"
} >> "$GITHUB_ENV"
export UMN_AI_GPU_BACKEND="$GPU_BACKEND" UMN_AI_GPU_NAME="$GPU_NAME"
nohup .venv/bin/python scripts/umn_ai_worker.py \
  --instance-id "$INSTANCE_ID" --admin-ip "$ADMIN_IP" --tailscale-ip "$TAILSCALE_IP" \
  --token-file "$TOKEN_FILE" --model qwen3:4b --port 11435 \
  > logs/umn-ai-worker-agent.log 2>&1 </dev/null &
echo $! > runtime/umn-ai-worker-agent.pid
echo "[UMN AI Worker] Private worker is healthy on $TAILSCALE_IP:11435; heartbeat agent PID=$!"
