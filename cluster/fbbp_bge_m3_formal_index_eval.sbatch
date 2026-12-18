#!/bin/bash
#SBATCH -J fbbp_bge_natural_eval
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 04:00:00
#SBATCH -o logs/fbbp_bge_formal_eval_%j.out
#SBATCH -e logs/fbbp_bge_formal_eval_%j.err

set -euo pipefail

ROOT="${FBBP_CLUSTER_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
APP="$ROOT/app"
PY="/data/run01/<cluster_user>/vllm_smoke/env310/bin/python"
PG_IMAGE="$ROOT/images/pgvector-0.8.2-pg16.sif"
MODEL_DIR="$ROOT/models/modelscope_cache/BAAI/bge-m3"
RUN_DIR="$ROOT/runs/bge_m3_formal_index_eval_${SLURM_JOB_ID}"
PG_PORT="$((16432 + SLURM_JOB_ID % 1000))"
PG_PASSWORD="ragkb"

mkdir -p "$RUN_DIR/pgdata" "$RUN_DIR/pgsocket" "$RUN_DIR/logs"
source /etc/profile.d/modules.sh 2>/dev/null || source /usr/share/Modules/init/bash 2>/dev/null || true
module load apptainer/1.2.4
export APPTAINER_CACHEDIR="$ROOT/apptainer_cache"
export APPTAINER_TMPDIR="$ROOT/tmp"
export LD_LIBRARY_PATH="/data/apps_4090/miniforge3/24.1.2/lib:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="$APP/llm-rag-knowledge-base/src:${PYTHONPATH:-}"
export PGHOST=127.0.0.1 PGPORT="$PG_PORT" PGDATABASE=ragkb PGUSER=ragkb PGPASSWORD="$PG_PASSWORD"
export PGTABLE=rag_documents_bge_m3_formal
export EMBEDDING_PROVIDER=bge_m3 EMBEDDING_MODEL="$MODEL_DIR" EMBEDDING_DIM=1024
export BGE_M3_USE_FP16=auto BGE_M3_BATCH_SIZE=32 BGE_M3_MAX_LENGTH=1024
export RETRIEVAL_STRATEGY=dense RETRIEVAL_MODE=dense RERANKER_ENABLED=0
export EVAL_SUITE="${EVAL_SUITE:-natural_entity_challenge}"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1

cleanup() { kill "${PG_PID:-}" 2>/dev/null || true; }
trap cleanup EXIT

apptainer exec --bind "$RUN_DIR/pgdata:/var/lib/postgresql/data" \
  --bind "$RUN_DIR/pgsocket:/var/run/postgresql" \
  --env POSTGRES_DB=ragkb --env POSTGRES_USER=ragkb --env POSTGRES_PASSWORD="$PG_PASSWORD" \
  "$PG_IMAGE" docker-entrypoint.sh postgres -p "$PG_PORT" -c listen_addresses=127.0.0.1 \
  > "$RUN_DIR/logs/postgres.log" 2>&1 &
PG_PID=$!
for _ in $(seq 1 90); do
  if apptainer exec "$PG_IMAGE" pg_isready -h 127.0.0.1 -p "$PG_PORT" -U ragkb >/dev/null 2>&1; then break; fi
  sleep 2
done
apptainer exec --env PGPASSWORD="$PG_PASSWORD" "$PG_IMAGE" \
  psql -h 127.0.0.1 -p "$PG_PORT" -U ragkb -d ragkb -v ON_ERROR_STOP=1 \
  -c 'CREATE EXTENSION IF NOT EXISTS vector' > "$RUN_DIR/pgvector_probe.txt"

APP="$APP" RUN_DIR="$RUN_DIR" "$PY" - <<'PY'
import json
import os
import re
import time
from copy import copy
from pathlib import Path

from ragkb.config import Settings
from ragkb.embeddings import embed_texts
from ragkb.ingest.pipeline import run_ingest
from ragkb.retrieval.retriever import _merge_results
from ragkb.retrieval.strategies import reciprocal_rank_fusion
from ragkb.storage import pgvector_store


def card_fields(content: str) -> dict[str, str]:
    values = {}
    for line in content.splitlines():
        if line.startswith("- ") and ":" in line:
            key, value = line[2:].split(":", 1)
            values[key.strip()] = value.strip()
    return values


root = Path(os.environ["APP"])
run_dir = Path(os.environ["RUN_DIR"])
snapshot = root / "fbbp-mcp-rag-server" / "formal_snapshots" / "fbbp_private_v2026_04"
settings = Settings()

warm_started = time.perf_counter()
warm_vector = embed_texts(["BGE-M3 warmup for FBBP formal retrieval."], settings)[0]
warmup_ms = round((time.perf_counter() - warm_started) * 1000, 2)

pgvector_store.reset_table(settings)
sources = [
    snapshot / "raw_records.jsonl",
    snapshot / "protein_cards_v2.jsonl",
    snapshot / "interaction_cards_v2.jsonl",
]
ingest_started = time.perf_counter()
counts = {
    path.name: run_ingest(str(path), settings=settings, chunk_size=800, chunk_overlap=120, batch_size=128)
    for path in sources
}
ingest_ms = round((time.perf_counter() - ingest_started) * 1000, 2)

cards = []
all_cards = []
for line in (snapshot / "interaction_cards_v2.jsonl").read_text(encoding="utf-8").splitlines():
    row = json.loads(line)
    fields = card_fields(str(row.get("content") or ""))
    interaction_id = str((row.get("metadata") or {}).get("interaction_id") or fields.get("Interaction ID") or "").strip()
    canonical_name = str(fields.get("Canonical Name") or "").strip()
    scaffold = str(fields.get("Scaffold Type") or "").strip()
    if interaction_id:
        organism = str(fields.get("Organism") or "").strip()
        all_cards.append((row, interaction_id, canonical_name, organism, scaffold))

suite_name = os.environ.get("EVAL_SUITE", "natural_entity_challenge")
if suite_name == "natural_entity_challenge":
    entity_counts = {}
    for _, _, canonical_name, organism, _ in all_cards:
        if canonical_name and organism:
            entity_counts[(canonical_name, organism)] = entity_counts.get((canonical_name, organism), 0) + 1
    cards = [
        item for item in all_cards
        if item[2] and item[3] and entity_counts[(item[2], item[3])] == 1
    ]
else:
    cards = all_cards

strategy_settings = {}
for name, mode, lexical in (
    ("dense", "semantic", "fts"),
    ("fts", "keyword", "fts"),
    ("weighted_hybrid_fts", "hybrid", "fts"),
    ("rrf_hybrid_fts", "hybrid", "fts"),
):
    current = copy(settings)
    current.retrieval_strategy = "rrf_hybrid" if name == "rrf_hybrid_fts" else (
        "weighted_hybrid" if name == "weighted_hybrid_fts" else name
    )
    current.retrieval_mode = mode
    current.lexical_backend = lexical
    current.reranker_enabled = False
    strategy_settings[name] = current

details = []
for row, interaction_id, canonical_name, organism, scaffold in cards:
    if suite_name == "natural_entity_challenge":
        query = f"Locate the evidence card for {canonical_name} from {organism}"
        if scaffold:
            query += f" with a {scaffold} scaffold"
        query += "."
    else:
        query = f"Find the FBBP interaction evidence for {interaction_id}"
        if canonical_name:
            query += f", protein {canonical_name}"
        if scaffold:
            query += f", scaffold {scaffold}"
        query += "."
    expected_chunk = str(row.get("chunk_id"))
    vector_started = time.perf_counter()
    vector = embed_texts([query], settings)[0]
    embedding_ms = round((time.perf_counter() - vector_started) * 1000, 2)
    dense_started = time.perf_counter()
    dense_results = pgvector_store.search(vector, top_k=8, settings=strategy_settings["dense"])
    dense_ms = round((time.perf_counter() - dense_started) * 1000, 2)
    fts_started = time.perf_counter()
    fts_results = pgvector_store.fts_search(query, top_k=8, settings=strategy_settings["fts"])
    fts_ms = round((time.perf_counter() - fts_started) * 1000, 2)
    fusion_started = time.perf_counter()
    weighted_results = _merge_results(query, dense_results, fts_results, strategy_settings["weighted_hybrid_fts"])
    rrf_results = reciprocal_rank_fusion({"dense_bge_m3": dense_results, "postgres_fts": fts_results}, k=settings.rrf_k)
    fusion_ms = round((time.perf_counter() - fusion_started) * 1000, 2)
    strategy_outputs = {
        "dense": (dense_results, dense_ms),
        "fts": (fts_results, fts_ms),
        "weighted_hybrid_fts": (weighted_results, round(dense_ms + fts_ms + fusion_ms, 2)),
        "rrf_hybrid_fts": (rrf_results, round(dense_ms + fts_ms + fusion_ms, 2)),
    }
    for strategy_name, (results, retrieval_ms) in strategy_outputs.items():
        returned_chunks = [str(item.get("chunk_id") or "") for item in results]
        rank = next((idx for idx, chunk in enumerate(returned_chunks, start=1) if chunk == expected_chunk), None)
        details.append({
            "strategy": strategy_name,
            "query": query,
            "expected_chunk_id": expected_chunk,
            "returned_chunk_ids": returned_chunks,
            "rank": rank,
            "recall_at_5": rank is not None,
            "reciprocal_rank_at_5": round(1 / rank, 6) if rank else 0.0,
            "embedding_latency_ms": embedding_ms,
            "retrieval_latency_ms": retrieval_ms,
        })

metrics_by_strategy = {}
for strategy_name in strategy_settings:
    rows = [item for item in details if item["strategy"] == strategy_name]
    metrics_by_strategy[strategy_name] = {
        "queries": len(rows),
        "recall_at_5": round(sum(item["recall_at_5"] for item in rows) / len(rows), 6) if rows else 0.0,
        "mrr_at_5": round(sum(item["reciprocal_rank_at_5"] for item in rows) / len(rows), 6) if rows else 0.0,
        "mean_retrieval_latency_ms": round(sum(item["retrieval_latency_ms"] for item in rows) / len(rows), 2) if rows else 0.0,
    }

summary = {
    "evaluation_type": suite_name,
    "scope": "Natural-language entity requests are deterministically derived from unique formal card fields and exclude interaction IDs. This is a large regression challenge, not an independently authored human test set.",
    "embedding": {
        "provider": settings.embedding_provider,
        "model": settings.resolved_embedding_model(),
        "dimension": settings.embedding_dim,
        "warmup_ms": warmup_ms,
        "warmup_vector_dimension": len(warm_vector),
    },
    "ingest": {"files": counts, "total": sum(counts.values()), "elapsed_ms": ingest_ms},
    "metrics_by_strategy": metrics_by_strategy,
}
(run_dir / "bge_m3_formal_index_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
(run_dir / "bge_m3_formal_index_details.jsonl").write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in details), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False))
PY

cat "$RUN_DIR/bge_m3_formal_index_summary.json"
