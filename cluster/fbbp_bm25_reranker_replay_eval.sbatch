#!/bin/bash
# Re-rank the frozen candidates produced by the real ParadeDB BM25 job. The
# replay keeps candidate generation fixed so rank changes are attributable to
# BAAI/bge-reranker-v2-m3 alone.
#SBATCH -J fbbp_bm25_rerank
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 02:00:00
#SBATCH -o logs/fbbp_bm25_rerank_%j.out
#SBATCH -e logs/fbbp_bm25_rerank_%j.err

set -euo pipefail
ROOT="${FBBP_CLUSTER_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
APP="$ROOT/app"
PY="/data/run01/<cluster_user>/vllm_smoke/env310/bin/python"
BM25_RUN="${BM25_RUN:-$ROOT/runs/paradedb_bm25_formal_5422368}"
RUN_DIR="$ROOT/runs/bm25_reranker_replay_${SLURM_JOB_ID}"
RERANKER_MODEL="$ROOT/models/modelscope_cache/BAAI/bge-reranker-v2-m3"

mkdir -p "$RUN_DIR"
test -s "$BM25_RUN/paradedb_bm25_formal_details.jsonl"
test -s "$RERANKER_MODEL/model.safetensors"
export PYTHONPATH="$APP/llm-rag-knowledge-base/src:${PYTHONPATH:-}"
export RERANKER_MODEL HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1

APP="$APP" BM25_RUN="$BM25_RUN" RUN_DIR="$RUN_DIR" "$PY" - <<'PY'
import json
import os
import time
from pathlib import Path

from ragkb.config import Settings
from ragkb.retrieval.reranker import rerank_results

root = Path(os.environ["APP"])
bm25_run = Path(os.environ["BM25_RUN"])
run_dir = Path(os.environ["RUN_DIR"])
snapshot = root / "fbbp-mcp-rag-server" / "formal_snapshots" / "fbbp_private_v2026_04"

content_by_key = {}
for filename in ("raw_records.jsonl", "protein_cards_v2.jsonl", "interaction_cards_v2.jsonl"):
    for line in (snapshot / filename).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = (str(row.get("source") or filename), str(row.get("chunk_id") or ""))
        content_by_key[key] = str(row.get("content") or "")

settings = Settings()
settings.reranker_enabled = True
settings.reranker_provider = "flagembedding"
settings.reranker_model = os.environ["RERANKER_MODEL"]
settings.rerank_cache_enabled = False
settings.reranker_top_n = 8

details = []
warmup_ms = None
for index, line in enumerate((bm25_run / "paradedb_bm25_formal_details.jsonl").read_text(encoding="utf-8").splitlines()):
    source_row = json.loads(line)
    candidates = []
    for item in source_row.get("returned") or []:
        key = (str(item.get("source") or ""), str(item.get("chunk_id") or ""))
        content = content_by_key.get(key)
        if content:
            candidates.append({"source": key[0], "chunk_id": key[1], "content": content, "metadata": {}, "score": float(item.get("score") or 0.0)})
    if not candidates:
        raise RuntimeError(f"No replay candidates for query index {index}")
    started = time.perf_counter()
    reranked = rerank_results(str(source_row["query"]), candidates, settings)
    rerank_ms = round((time.perf_counter() - started) * 1000, 2)
    if warmup_ms is None:
        warmup_ms = rerank_ms
    expected = tuple(source_row["expected"])
    base_rank = source_row.get("rank")
    rerank_rank = next((position for position, item in enumerate(reranked, 1) if (str(item["source"]), str(item["chunk_id"])) == expected), None)
    details.append({
        "query": source_row["query"],
        "expected": expected,
        "bm25_rank": base_rank,
        "rerank_rank": rerank_rank,
        "bm25_recall_at_5": bool(base_rank and base_rank <= 5),
        "rerank_recall_at_5": bool(rerank_rank and rerank_rank <= 5),
        "bm25_rr_at_5": round(1 / base_rank, 6) if base_rank and base_rank <= 5 else 0.0,
        "rerank_rr_at_5": round(1 / rerank_rank, 6) if rerank_rank and rerank_rank <= 5 else 0.0,
        "bm25_latency_ms": float(source_row.get("latency_ms") or 0.0),
        "rerank_latency_ms": rerank_ms,
        "total_latency_ms": round(float(source_row.get("latency_ms") or 0.0) + rerank_ms, 2),
        "candidates": [{"source": item["source"], "chunk_id": item["chunk_id"], "bm25_score": item.get("score"), "rerank_score": item.get("rerank_score")} for item in reranked],
    })

def summarize(prefix):
    ranks = [row[f"{prefix}_rank"] for row in details]
    latencies = sorted(row[f"{prefix}_latency_ms"] for row in details)
    return {
        "recall_at_5": round(sum(bool(rank and rank <= 5) for rank in ranks) / len(ranks), 6),
        "mrr_at_5": round(sum((1 / rank) if rank and rank <= 5 else 0.0 for rank in ranks) / len(ranks), 6),
        "mean_latency_ms": round(sum(latencies) / len(latencies), 2),
        "p95_latency_ms": latencies[max(0, int(len(latencies) * 0.95) - 1)],
    }

total_latencies = sorted(row["total_latency_ms"] for row in details)
summary = {
    "evaluation_type": "frozen_bm25_candidate_rerank_replay",
    "candidate_source": str(bm25_run / "paradedb_bm25_formal_details.jsonl"),
    "backend": "ParadeDB pg_search BM25 -> BAAI/bge-reranker-v2-m3",
    "queries": len(details),
    "candidate_top_k": 8,
    "output_top_k": 5,
    "reranker": {"provider": settings.reranker_provider, "model": settings.resolved_reranker_model(), "first_query_warmup_ms": warmup_ms},
    "bm25": summarize("bm25"),
    "bm25_plus_reranker": summarize("rerank"),
    "total_pipeline_latency": {"mean_ms": round(sum(total_latencies) / len(total_latencies), 2), "p95_ms": total_latencies[max(0, int(len(total_latencies) * 0.95) - 1)]},
}
(run_dir / "bm25_reranker_replay_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
(run_dir / "bm25_reranker_replay_details.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in details), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False))
PY
cat "$RUN_DIR/bm25_reranker_replay_summary.json"
