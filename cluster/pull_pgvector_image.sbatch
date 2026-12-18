#!/bin/bash
#SBATCH -J fbbp_pgvector_pull
#SBATCH -p cpusx
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH -t 00:30:00
#SBATCH -o logs/fbbp_pgvector_pull_%j.out
#SBATCH -e logs/fbbp_pgvector_pull_%j.err

# Pre-stage the exact pgvector image used by llm-rag-knowledge-base.  This runs
# separately from GPU work so database image preparation and model serving have
# independent audit trails.
set -euo pipefail

ROOT="${FBBP_CLUSTER_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
source /etc/profile.d/modules.sh 2>/dev/null || source /usr/share/Modules/init/bash 2>/dev/null || true
module load apptainer/1.2.4
export APPTAINER_CACHEDIR="$ROOT/apptainer_cache"
export APPTAINER_TMPDIR="$ROOT/tmp"
export TMPDIR="$ROOT/tmp"
mkdir -p "$APPTAINER_CACHEDIR" "$APPTAINER_TMPDIR" "$ROOT/images"

IMAGE="$ROOT/images/pgvector-0.8.2-pg16.sif"
apptainer pull --force "$IMAGE" docker://pgvector/pgvector:0.8.2-pg16
apptainer inspect "$IMAGE" > "$ROOT/images/pgvector-0.8.2-pg16.inspect.json"
sha256sum "$IMAGE" > "$ROOT/images/pgvector-0.8.2-pg16.sif.sha256"
ls -lh "$IMAGE"
