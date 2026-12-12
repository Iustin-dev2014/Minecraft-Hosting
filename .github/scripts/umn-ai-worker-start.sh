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
GGML_CUDA=OFF
GGML_HIP=OFF
GGML_SYCL=OFF
GGML_VULKAN=OFF
GPU_LAYERS=0
if command -v nvidia-smi >/dev/null 2>&1 && command -v nvcc >/dev/null 2>&1; then
  GPU_BACKEND="cuda"
  GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1 || true)"
  GGML_CUDA=ON
  GPU_LAYERS=99
elif command -v rocminfo >/dev/null 2>&1 && command -v hipcc >/dev/null 2>&1; then
  GPU_BACKEND="rocm"
  GPU_NAME="$(rocminfo 2>/dev/null | awk -F: '/Name:.*gfx/{gsub(/^[[:space:]]+/, "", $2); print $2; exit}')"
  GGML_HIP=ON
  GPU_LAYERS=99
elif command -v sycl-ls >/dev/null 2>&1 && command -v icx >/dev/null 2>&1; then
  GPU_BACKEND="sycl"
  GPU_NAME="$(sycl-ls 2>/dev/null | head -n 1)"
  GGML_SYCL=ON
  GPU_LAYERS=99
elif command -v vulkaninfo >/dev/null 2>&1 && command -v glslc >/dev/null 2>&1; then
  if vulkaninfo --summary 2>/dev/null | grep -Eq 'deviceType[[:space:]]*=[[:space:]]*PHYSICAL_DEVICE_TYPE_(DISCRETE|INTEGRATED)_GPU'; then
    GPU_BACKEND="vulkan"
    GPU_NAME="$(vulkaninfo --summary 2>/dev/null | awk -F= '/deviceName/{gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit}')"
    GGML_VULKAN=ON
    GPU_LAYERS=99
  fi
fi
echo "[UMN AI Worker] GPU scan: backend=$GPU_BACKEND name=${GPU_NAME:-none}; CPU fallback remains enabled."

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
      GPU_NAME=""
      GGML_CUDA=OFF
      GGML_HIP=OFF
      GGML_SYCL=OFF
      GGML_VULKAN=OFF
      GPU_LAYERS=0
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

DRAFT_MODEL_FILE="$ROOT/.umn-ai-models/Qwen3-0.6B-Q4_K_M.gguf"
if [[ ! -s "$DRAFT_MODEL_FILE" ]]; then
  echo "[UMN AI Worker] Downloading the small speculative decoding draft model (optional)."
  if curl -fL --retry 3 --retry-all-errors --connect-timeout 15 \
    "https://huggingface.co/SandLogicTechnologies/Qwen3-GGUF/resolve/18f7940/Qwen_Qwen3-0.6B-Q4_K_M.gguf" \
    -o "$DRAFT_MODEL_FILE"; then
    if ! echo "9acfc1e001311f34b4252001b626f2e466d592a42065f66571bff3790d4e1b14  $DRAFT_MODEL_FILE" | sha256sum -c -; then
      rm -f "$DRAFT_MODEL_FILE"
    fi
  else
    rm -f "$DRAFT_MODEL_FILE"
  fi
fi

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
SPEC_ARGS=()
if [[ -s "$DRAFT_MODEL_FILE" ]] && grep -q -- '--spec-draft-model' <<< "$LLAMA_HELP" && grep -q -- '--spec-type' <<< "$LLAMA_HELP"; then
  SPEC_ARGS=(--spec-type draft-simple --spec-draft-model "$DRAFT_MODEL_FILE" --spec-draft-n-max 4 --spec-draft-threads 1)
fi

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

echo "[UMN AI Worker] Starting Qwen3 worker with CPU quota=$CPU_QUOTA% ($THREADS threads); GPU=$GPU_BACKEND."
if [[ "${#SPEC_ARGS[@]}" -gt 0 ]] && start_worker_server "${FLASH_ARGS[@]}" "${SPEC_ARGS[@]}"; then
  echo "[UMN AI Worker] Speculative decoding enabled."
elif start_worker_server "${FLASH_ARGS[@]}"; then
  echo "[UMN AI Worker] Started without speculative decoding."
elif [[ "$GPU_BACKEND" != "none" ]]; then
  echo "::warning::GPU runtime failed; retrying the worker on CPU with the same 50% CPU quota."
  GPU_BACKEND="none"
  GPU_NAME=""
  GPU_LAYERS=0
  for index in "${!BASE_ARGS[@]}"; do
    if [[ "${BASE_ARGS[$index]}" == "--n-gpu-layers" ]]; then
      BASE_ARGS[$((index + 1))]="0"
      break
    fi
  done
  start_worker_server || start_worker_server
else
  start_worker_server
fi

{
  echo "UMN_AI_GPU_BACKEND=$GPU_BACKEND"
  echo "UMN_AI_GPU_NAME=$GPU_NAME"
  echo "UMN_AI_DISTRIBUTED_WORKER=true"
} >> "$GITHUB_ENV"
export UMN_AI_GPU_BACKEND="$GPU_BACKEND" UMN_AI_GPU_NAME="$GPU_NAME"
nohup .venv/bin/python scripts/umn_ai_worker.py \
  --instance-id "$INSTANCE_ID" --admin-ip "$ADMIN_IP" --tailscale-ip "$TAILSCALE_IP" \
  --token-file "$TOKEN_FILE" --model qwen3:4b --port 11435 \
  > logs/umn-ai-worker-agent.log 2>&1 </dev/null &
echo $! > runtime/umn-ai-worker-agent.pid
echo "[UMN AI Worker] Private worker is healthy on $TAILSCALE_IP:11435; heartbeat agent PID=$!"
