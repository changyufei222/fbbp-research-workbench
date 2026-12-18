#!/bin/bash
#SBATCH -J fbbp_bge_m3_smoke
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 00:20:00
#SBATCH -o logs/fbbp_bge_m3_smoke_%j.out
#SBATCH -e logs/fbbp_bge_m3_smoke_%j.err

set -euo pipefail

ROOT="${FBBP_CLUSTER_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
PY="/data/run01/<cluster_user>/vllm_smoke/env310/bin/python"
MODEL_DIR="$ROOT/models/modelscope_cache/BAAI/bge-m3"
RUN_DIR="$ROOT/runs/bge_m3_embedding_smoke_${SLURM_JOB_ID}"

mkdir -p "$RUN_DIR"
export PYTHONPATH="$ROOT/app/llm-rag-knowledge-base/src:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="/data/apps_4090/miniforge3/24.1.2/lib:${LD_LIBRARY_PATH:-}"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export EMBEDDING_PROVIDER=bge_m3 EMBEDDING_MODEL="$MODEL_DIR" EMBEDDING_DIM=1024
export BGE_M3_USE_FP16=auto BGE_M3_BATCH_SIZE=4 BGE_M3_MAX_LENGTH=1024

"$PY" - <<'PY' > "$RUN_DIR/result.json"
import json
import os
import time

import torch

from ragkb.config import Settings
from ragkb.embeddings import embed_texts

settings = Settings()
texts = [
    "Adnectin interaction evidence and target protein.",
    "The tenth type III domain of human fibronectin is an Adnectin scaffold.",
    "蛋白相互作用证据与结构化溯源查询。",
]
started = time.perf_counter()
vectors = embed_texts(texts, settings)
elapsed_ms = (time.perf_counter() - started) * 1000
norms = [round(sum(value * value for value in vector) ** 0.5, 6) for vector in vectors]
print(json.dumps({
    "embedding_provider": settings.embedding_provider,
    "model": settings.resolved_embedding_model(),
    "embedding_dim": settings.embedding_dim,
    "vector_count": len(vectors),
    "returned_dimensions": [len(vector) for vector in vectors],
    "norms": norms,
    "latency_ms": round(elapsed_ms, 2),
    "cuda_available": torch.cuda.is_available(),
    "cuda_device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
}, ensure_ascii=False))
PY

cat "$RUN_DIR/result.json"
