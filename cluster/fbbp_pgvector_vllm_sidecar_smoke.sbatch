#!/bin/bash
#SBATCH -J fbbp_stack_smoke
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 00:20:00
#SBATCH -o logs/fbbp_stack_smoke_%j.out
#SBATCH -e logs/fbbp_stack_smoke_%j.err

set -euo pipefail
ROOT="${FBBP_CLUSTER_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
PG_IMAGE="$ROOT/images/pgvector-0.8.2-pg16.sif"
ENV="/data/run01/<cluster_user>/vllm_smoke/env310"
MODEL_DIR="/data/run01/<cluster_user>/vllm_smoke/models/Qwen2.5-1.5B-Instruct"
RUN_DIR="$ROOT/runs/pgvector_vllm_sidecar_${SLURM_JOB_ID}"
PG_PORT="$((15432 + SLURM_JOB_ID % 1000))"
LLM_PORT="$((20000 + SLURM_JOB_ID % 1000))"
PG_PASSWORD="ragkb"
mkdir -p "$RUN_DIR/pgdata" "$RUN_DIR/pgsocket"

source /etc/profile.d/modules.sh 2>/dev/null || source /usr/share/Modules/init/bash 2>/dev/null || true
module load apptainer/1.2.4
export APPTAINER_CACHEDIR="$ROOT/apptainer_cache"
export APPTAINER_TMPDIR="$ROOT/tmp"
export LD_LIBRARY_PATH="$ENV/lib:/data/apps_4090/miniforge3/24.1.2/lib:${LD_LIBRARY_PATH:-}"
export no_proxy=127.0.0.1,localhost
export NO_PROXY=127.0.0.1,localhost
nvidia-smi > "$RUN_DIR/nvidia_smi.txt"

apptainer exec --bind "$RUN_DIR/pgdata:/var/lib/postgresql/data" --bind "$RUN_DIR/pgsocket:/var/run/postgresql" \
  --env POSTGRES_DB=ragkb --env POSTGRES_USER=ragkb --env POSTGRES_PASSWORD="$PG_PASSWORD" \
  "$PG_IMAGE" docker-entrypoint.sh postgres -p "$PG_PORT" -c listen_addresses=127.0.0.1 \
  > "$RUN_DIR/postgres.log" 2>&1 &
PG_PID=$!
cleanup() { kill "$PG_PID" "${VLLM_PID:-}" 2>/dev/null || true; }
trap cleanup EXIT

for _ in $(seq 1 60); do
  if apptainer exec "$PG_IMAGE" pg_isready -h 127.0.0.1 -p "$PG_PORT" -U ragkb >/dev/null 2>&1; then break; fi
  sleep 2
done
apptainer exec --env PGPASSWORD="$PG_PASSWORD" "$PG_IMAGE" \
  psql -h 127.0.0.1 -p "$PG_PORT" -U ragkb -d ragkb -v ON_ERROR_STOP=1 \
  -c 'CREATE EXTENSION IF NOT EXISTS vector' -c "SELECT extversion FROM pg_extension WHERE extname = 'vector'" \
  > "$RUN_DIR/pgvector_probe.txt"

"$ENV/bin/python" -m vllm.entrypoints.openai.api_server --model "$MODEL_DIR" \
  --served-model-name qwen2.5-1.5b-instruct --host 127.0.0.1 --port "$LLM_PORT" \
  --dtype auto --max-model-len 2048 --gpu-memory-utilization 0.70 > "$RUN_DIR/vllm.log" 2>&1 &
VLLM_PID=$!
for _ in $(seq 1 90); do
  if "$ENV/bin/python" -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:$LLM_PORT/health', timeout=3).read().decode())" > "$RUN_DIR/vllm_health.json"; then break; fi
  sleep 2
done
test -s "$RUN_DIR/vllm_health.json"
printf '{"postgres_port": %s, "vllm_port": %s, "pgvector": "ready", "vllm": "ready"}\n' "$PG_PORT" "$LLM_PORT" > "$RUN_DIR/summary.json"
cat "$RUN_DIR/summary.json"
