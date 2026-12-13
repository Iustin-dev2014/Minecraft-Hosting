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

QWEN_FILE="$ROOT/.umn-ai-models/Qwen3-4B-Q4_K_M.gguf"
GEMMA_FILE="$ROOT/.umn-ai-models/gemma-4-E2B-it-Q4_0.gguf"
QWEN35_FILE="$ROOT/.umn-ai-models/Qwen3.5-4B-Q4_K_M.gguf"
QWEN35_MMPROJ="$ROOT/.umn-ai-models/mmproj-Qwen3.5-4B-BF16.gguf"
if [[ ! -s "$QWEN_FILE" ]]; then
  echo "[UMN AI Worker] Downloading Qwen3-4B Q4_K_M."
  curl -fL --retry 5 --retry-all-errors --connect-timeout 15 \
    "https://huggingface.co/ggml-org/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf?download=true" \
    -o "$QWEN_FILE"
fi
test -s "$QWEN_FILE"
if [[ ! -s "$GEMMA_FILE" ]]; then
  echo "[UMN AI Worker] Downloading official Gemma 4 E2B instruction-tuned Q4_0 GGUF (2.84 GB)."
  if ! curl -fL --retry 5 --retry-all-errors --connect-timeout 15 \
    "https://huggingface.co/ggml-org/gemma-4-E2B-it-GGUF/resolve/main/gemma-4-E2B-it-Q4_0.gguf?download=true" \
    -o "$GEMMA_FILE"; then
    echo "::warning::Gemma 4 E2B download failed; Qwen3-4B will remain available."
    rm -f "$GEMMA_FILE"
  fi
fi
if [[ -s "$GEMMA_FILE" ]]; then
  EXPECTED_GEMMA_SHA="8e30dff3ac4c8434c49a7036fa15564bdbb6044e42bf04550bf1a096ad7e6a52"
  ACTUAL_GEMMA_SHA="$(sha256sum "$GEMMA_FILE" | awk '{print $1}')"
  if [[ "$ACTUAL_GEMMA_SHA" != "$EXPECTED_GEMMA_SHA" ]]; then
    echo "::warning::Gemma GGUF checksum mismatch; refusing to run the model."
    rm -f "$GEMMA_FILE"
  fi
fi
if [[ ! -s "$QWEN35_FILE" ]]; then
  curl -fL --retry 5 --retry-all-errors --connect-timeout 15 "https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf?download=true" -o "$QWEN35_FILE" || rm -f "$QWEN35_FILE"
fi
if [[ -s "$QWEN35_FILE" && ! -s "$QWEN35_MMPROJ" ]]; then
  curl -fL --retry 5 --retry-all-errors --connect-timeout 15 "https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/main/mmproj-Qwen3.5-4B-BF16.gguf?download=true" -o "$QWEN35_MMPROJ" || { rm -f "$QWEN35_FILE" "$QWEN35_MMPROJ"; }
fi
rm -f "$ROOT/.umn-ai-models/Qwen3-0.6B-Q4_K_M.gguf"

CORES="$(nproc)"
THREADS="$CORES"
[[ "$THREADS" -ge 1 ]] || THREADS=1
sudo tee /etc/systemd/system/umn-ai.slice >/dev/null <<'SLICE'
[Unit]
Description=UMN AI shared inference CPU budget
[Slice]
CPUAccounting=yes
SLICE
sudo systemctl daemon-reload
sudo systemctl start umn-ai.slice
sudo systemctl set-property --runtime umn-ai.slice CPUQuota="$((CORES * 90))%"
( while sleep 5; do
    LOAD1="$(awk '{print $1}' /proc/loadavg)"
    if awk -v load="$LOAD1" -v cores="$CORES" 'BEGIN{exit !(load/cores >= 0.30)}'; then TARGET=75; else TARGET=90; fi
    sudo systemctl set-property --runtime umn-ai.slice CPUQuota="$((CORES * TARGET))%" >/dev/null 2>&1 || true
  done ) >/dev/null 2>&1 &
echo $! > "$ROOT/runtime/umn-ai-cpu-budget.pid"
echo "[UMN AI Worker] Dynamic shared runner budget: 75% busy / 90% idle."
LLAMA_HELP="$(/usr/local/bin/llama-server --help 2>&1 || true)"
FLASH_ARGS=()
if grep -q -- '--flash-attn' <<< "$LLAMA_HELP"; then FLASH_ARGS=(--flash-attn on); fi
DEFRAG_ARGS=()
if grep -q -- '--defrag-thold' <<< "$LLAMA_HELP"; then DEFRAG_ARGS=(--defrag-thold 0.1); fi

make_token() {
  local file="$1"
  python3 - "$file" <<'PY'
import os,re,secrets,sys
from pathlib import Path
p=Path(sys.argv[1])
value=p.read_text(encoding="utf-8").strip() if p.exists() else ""
if not re.fullmatch(r"[A-Za-z0-9_-]{40,160}", value):
    p.write_text(secrets.token_urlsafe(48)+"\n",encoding="ascii")
os.chmod(p,0o600)
PY
  chmod 600 "$file"
}
QWEN_TOKEN="$ROOT/runtime/umn-ai-worker-qwen-api-key.txt"
GEMMA_TOKEN="$ROOT/runtime/umn-ai-worker-gemma-api-key.txt"
QWEN35_TOKEN="$ROOT/runtime/umn-ai-worker-qwen35-api-key.txt"
make_token "$QWEN_TOKEN"
if [[ -s "$GEMMA_FILE" ]]; then make_token "$GEMMA_TOKEN"; fi
if [[ -s "$QWEN35_FILE" && -s "$QWEN35_MMPROJ" ]]; then make_token "$QWEN35_TOKEN"; fi

start_worker_model() {
  local UNIT="$1" MODEL_FILE="$2" ALIAS="$3" PORT="$4" TOKEN_FILE="$5" LOG_FILE="$6" MODEL_GPU_LAYERS="$7"
  local MODEL_MMPROJ="${8:-}" MODEL_CTX="${9:-8192}"
  local MODEL_BATCH="${10:-1024}" MODEL_UBATCH="${11:-512}"
  local -a MODEL_ARGS=(
    --model "$MODEL_FILE" --alias "$ALIAS"
    --host "$TAILSCALE_IP" --port "$PORT"
    --ctx-size "${MODEL_CTX:-8192}" --threads "$THREADS" --threads-batch "$THREADS"
    --batch-size "$MODEL_BATCH" --ubatch-size "$MODEL_UBATCH" --parallel 1
    --cache-prompt --cache-reuse 128 --sse-ping-interval 5 --perf
    --n-gpu-layers "$MODEL_GPU_LAYERS" --jinja --reasoning off
    --cache-type-k q8_0 --cache-type-v q8_0 --metrics
    --api-key-file "$TOKEN_FILE"
  )
  if [[ -n "$MODEL_MMPROJ" ]]; then MODEL_ARGS+=(--mmproj "$MODEL_MMPROJ"); fi
  sudo systemctl stop "$UNIT.service" >/dev/null 2>&1 || true
  sudo systemd-run --unit="$UNIT" --slice=umn-ai.slice \
    --property="StandardOutput=append:$ROOT/$LOG_FILE" \
    --property="StandardError=append:$ROOT/$LOG_FILE" \
    --setenv="OMP_NUM_THREADS=$THREADS" --setenv="OPENBLAS_NUM_THREADS=$THREADS" \
    /usr/local/bin/llama-server "${MODEL_ARGS[@]}" "${FLASH_ARGS[@]}" "${DEFRAG_ARGS[@]}"
  for attempt in $(seq 1 90); do
    if curl -fsS "http://$TAILSCALE_IP:$PORT/health" >/dev/null 2>&1; then
      echo "[UMN AI Worker] $ALIAS is ready on private port $PORT."
      return 0
    fi
    if ! sudo systemctl is-active --quiet "$UNIT.service"; then break; fi
    sleep 2
  done
  sudo systemctl status "$UNIT.service" --no-pager -l || true
  tail -n 80 "$ROOT/$LOG_FILE" || true
  sudo systemctl stop "$UNIT.service" >/dev/null 2>&1 || true
  return 1
}

start_with_gpu_fallback() {
  local UNIT="$1" MODEL_FILE="$2" ALIAS="$3" PORT="$4" TOKEN_FILE="$5" LOG_FILE="$6"
  local MODEL_MMPROJ="${7:-}" MODEL_CTX="${8:-8192}"
  local MODEL_BATCH="${9:-1024}" MODEL_UBATCH="${10:-512}"
  if start_worker_model "$UNIT" "$MODEL_FILE" "$ALIAS" "$PORT" "$TOKEN_FILE" "$LOG_FILE" "$GPU_LAYERS" "$MODEL_MMPROJ" "$MODEL_CTX" "$MODEL_BATCH" "$MODEL_UBATCH"; then
    return 0
  fi
  local CPU_RESULT=1
  if [[ "$GPU_LAYERS" -gt 0 ]]; then
    echo "::warning::$ALIAS GPU startup failed; retrying with CPU while preserving the other model."
    if start_worker_model "$UNIT" "$MODEL_FILE" "$ALIAS" "$PORT" "$TOKEN_FILE" "$LOG_FILE" 0 "$MODEL_MMPROJ" "$MODEL_CTX" "$MODEL_BATCH" "$MODEL_UBATCH"; then
      return 0
    fi
  fi
  if [[ "$MODEL_BATCH" -gt 1024 || "$MODEL_UBATCH" -gt 512 ]]; then
    echo "::warning::$ALIAS tuned prefill batch failed; retrying with the stable 1024/512 batch."
    if start_worker_model "$UNIT" "$MODEL_FILE" "$ALIAS" "$PORT" "$TOKEN_FILE" "$LOG_FILE" 0 "$MODEL_MMPROJ" "$MODEL_CTX" 1024 512; then
      return 0
    fi
  fi
  return "$CPU_RESULT"
}

echo "[UMN AI Worker] Starting Qwen3-4B with adaptive shared runner CPU budget (75% busy / 90% idle)."
if ! start_with_gpu_fallback umn-ai-worker "$QWEN_FILE" qwen3:4b 11435 "$QWEN_TOKEN" logs/umn-ai-worker.log; then
  echo "::error::Qwen3-4B worker could not start on GPU or CPU."
  exit 1
fi

GEMMA_STARTED=false
if [[ -s "$GEMMA_FILE" ]]; then
  if start_with_gpu_fallback umn-ai-worker-gemma "$GEMMA_FILE" gemma4:e2b 11436 "$GEMMA_TOKEN" logs/umn-ai-worker-gemma.log; then
    GEMMA_STARTED=true
  else
    echo "::warning::Gemma 4 E2B worker could not start; Qwen3-4B remains available."
  fi
else
  echo "::warning::Gemma 4 E2B model file is missing; Qwen3-4B remains available."
fi

QWEN35_STARTED=false
if [[ -s "$QWEN35_FILE" && -s "$QWEN35_MMPROJ" ]]; then
  # Larger prompt batches target Qwen3.5 prompt prefill; decode settings stay unchanged.
  if start_with_gpu_fallback umn-ai-worker-qwen35 "$QWEN35_FILE" qwen35:4b 11437 "$QWEN35_TOKEN" logs/umn-ai-worker-qwen35.log "$QWEN35_MMPROJ" 4096 2048 1024; then
    QWEN35_STARTED=true
  else
    echo "::warning::Qwen3.5-4B failed to start; existing models remain available."
  fi
fi

if [[ "$GEMMA_STARTED" != "true" ]]; then
  echo "[UMN AI Worker] Gemma is unavailable; Qwen3-4B continues under the shared adaptive 80/90% runner CPU slice."
fi

GPU_OFFLOAD_LINE="$(grep -Eio 'offloaded [1-9][0-9]*/[0-9]+ layers to GPU' logs/umn-ai-worker*.log 2>/dev/null | tail -n 1 || true)"
if [[ "$GPU_BACKEND" != "none" && "$GPU_LAYERS" -gt 0 && -n "$GPU_OFFLOAD_LINE" ]]; then
  GPU_ACTIVE=true
  GPU_DETAIL="At least one selected model confirmed GPU offload: $GPU_OFFLOAD_LINE."
else
  GPU_ACTIVE=false
  GPU_LAYERS=0
  if [[ "$GPU_DETECTED" == "true" ]]; then
    GPU_DETAIL="GPU detected ($GPU_NAME), but no successful llama.cpp GPU layer offload was confirmed; CPU inference is active."
    GPU_BACKEND="none"
  else
    GPU_DETAIL="No supported GPU device detected; CPU inference is active."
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
  echo "UMN_AI_GEMMA4_WORKER=$GEMMA_STARTED"
  echo "UMN_AI_QWEN35_WORKER=$QWEN35_STARTED"
  echo "UMN_AI_RUNNER_CPU_BUDGET_POLICY=80_busy_90_idle"
} >> "$GITHUB_ENV"
export UMN_AI_GPU_BACKEND="$GPU_BACKEND" UMN_AI_GPU_NAME="$GPU_NAME"

nohup .venv/bin/python scripts/umn_ai_worker.py \
  --instance-id "$INSTANCE_ID" --admin-ip "$ADMIN_IP" --tailscale-ip "$TAILSCALE_IP" \
  --token-file "$QWEN_TOKEN" --model qwen3:4b --port 11435 \
  --runner-cpu-budget-percent 90 --model-cpu-budget-percent 90 \
  > logs/umn-ai-worker-agent.log 2>&1 </dev/null &
echo $! > runtime/umn-ai-worker-agent.pid
if [[ "$GEMMA_STARTED" == "true" ]]; then
  nohup .venv/bin/python scripts/umn_ai_worker.py \
    --instance-id "$INSTANCE_ID" --admin-ip "$ADMIN_IP" --tailscale-ip "$TAILSCALE_IP" \
    --token-file "$GEMMA_TOKEN" --model gemma4:e2b --port 11436 \
    --runner-cpu-budget-percent 90 --model-cpu-budget-percent 90 \
    > logs/umn-ai-worker-gemma-agent.log 2>&1 </dev/null &
  echo $! > runtime/umn-ai-worker-gemma-agent.pid
fi
if [[ "$QWEN35_STARTED" == "true" ]]; then
  nohup .venv/bin/python scripts/umn_ai_worker.py --instance-id "$INSTANCE_ID" --admin-ip "$ADMIN_IP" --tailscale-ip "$TAILSCALE_IP" --token-file "$QWEN35_TOKEN" --model qwen35:4b --port 11437 --runner-cpu-budget-percent 90 --model-cpu-budget-percent 90 > logs/umn-ai-worker-qwen35-agent.log 2>&1 </dev/null &
  echo $! > runtime/umn-ai-worker-qwen35-agent.pid
fi
echo "[UMN AI Worker] Qwen3-4B :11435; Gemma :11436=$GEMMA_STARTED; Qwen3.5 vision :11437=$QWEN35_STARTED. CPU budget 75% busy / 90% idle."
