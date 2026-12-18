#!/bin/bash
# Real ParadeDB pg_search BM25 evaluation over the formal FBBP snapshot.
#SBATCH -J fbbp_paradedb_bm25
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 04:00:00
#SBATCH -o logs/fbbp_paradedb_bm25_%j.out
#SBATCH -e logs/fbbp_paradedb_bm25_%j.err
set -euo pipefail
ROOT="${FBBP_CLUSTER_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
APP="$ROOT/app"
PY="/data/run01/<cluster_user>/vllm_smoke/env310/bin/python"
PG_IMAGE="$ROOT/images/pgvector-0.8.2-pg16.sif"
PG_SEARCH_DEB="$ROOT/paradedb_pkg/pg_search.deb"
PG_SEARCH_ROOT="$ROOT/paradedb_pkg/pg_search-root"
RUN_DIR="$ROOT/runs/paradedb_bm25_formal_${SLURM_JOB_ID}"
PG_PORT="$((17432 + SLURM_JOB_ID % 1000))"
PG_PASSWORD="ragkb"
mkdir -p "$RUN_DIR/pgdata" "$RUN_DIR/pgsocket" "$RUN_DIR/logs"
source /etc/profile.d/modules.sh 2>/dev/null || source /usr/share/Modules/init/bash 2>/dev/null || true
module load apptainer/1.2.4
export APPTAINER_CACHEDIR="$ROOT/apptainer_cache" APPTAINER_TMPDIR="$ROOT/tmp"
export PYTHONPATH="$APP/llm-rag-knowledge-base/src:${PYTHONPATH:-}"
export PGHOST=127.0.0.1 PGPORT="$PG_PORT" PGDATABASE=ragkb PGUSER=ragkb PGPASSWORD="$PG_PASSWORD"
test -s "$PG_SEARCH_DEB" || { echo "missing pg_search package: $PG_SEARCH_DEB" >&2; exit 2; }
if [ ! -s "$PG_SEARCH_ROOT/usr/lib/postgresql/16/lib/pg_search.so" ]; then
  mkdir -p "$PG_SEARCH_ROOT"
  ar p "$PG_SEARCH_DEB" data.tar.xz | tar -xJf - -C "$PG_SEARCH_ROOT"
fi
cleanup() { kill "${PG_PID:-}" 2>/dev/null || true; }
trap cleanup EXIT
PG_SEARCH_BIN="$PG_SEARCH_ROOT/usr/lib/postgresql/16/lib/pg_search.so"
PG_SEARCH_CONTROL="$PG_SEARCH_ROOT/usr/share/postgresql/16/extension/pg_search.control"
PG_SEARCH_SQL="$PG_SEARCH_ROOT/usr/share/postgresql/16/extension/pg_search--0.23.5.sql"
PARADE_BINDS="--bind $PG_SEARCH_BIN:/usr/lib/postgresql/16/lib/pg_search.so --bind $PG_SEARCH_CONTROL:/usr/share/postgresql/16/extension/pg_search.control --bind $PG_SEARCH_SQL:/usr/share/postgresql/16/extension/pg_search--0.23.5.sql"
apptainer exec $PARADE_BINDS --bind "$RUN_DIR/pgdata:/var/lib/postgresql/data" --bind "$RUN_DIR/pgsocket:/var/run/postgresql" --env POSTGRES_DB=ragkb --env POSTGRES_USER=ragkb --env POSTGRES_PASSWORD="$PG_PASSWORD" "$PG_IMAGE" docker-entrypoint.sh postgres -p "$PG_PORT" -c listen_addresses=127.0.0.1 -c shared_preload_libraries=pg_search > "$RUN_DIR/logs/postgres.log" 2>&1 &
PG_PID=$!
for _ in $(seq 1 120); do
  if apptainer exec $PARADE_BINDS "$PG_IMAGE" pg_isready -h 127.0.0.1 -p "$PG_PORT" -U ragkb >/dev/null 2>&1; then break; fi
  sleep 2
done
apptainer exec $PARADE_BINDS --env PGPASSWORD="$PG_PASSWORD" "$PG_IMAGE" psql -h 127.0.0.1 -p "$PG_PORT" -U ragkb -d ragkb -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION IF NOT EXISTS pg_search' -c "SELECT extversion FROM pg_extension WHERE extname = 'pg_search'" > "$RUN_DIR/pg_search_probe.txt"

APP="$APP" RUN_DIR="$RUN_DIR" "$PY" - <<'PY'
import json, math, os, re, time
from pathlib import Path
import psycopg
from psycopg.types.json import Jsonb
root = Path(os.environ["APP"]); run_dir = Path(os.environ["RUN_DIR"])
snapshot = root / "fbbp-mcp-rag-server" / "formal_snapshots" / "fbbp_private_v2026_04"
def connect():
    return psycopg.connect(host=os.environ["PGHOST"], port=int(os.environ["PGPORT"]), dbname=os.environ["PGDATABASE"], user=os.environ["PGUSER"], password=os.environ["PGPASSWORD"], connect_timeout=15)
def fields(content):
    out = {}
    for line in content.splitlines():
        if line.startswith("- ") and ":" in line:
            key, value = line[2:].split(":", 1); out[key.strip()] = value.strip()
    return out
def clean_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_json(v) for v in value]
    return value
rows = []
for filename in ("raw_records.jsonl", "protein_cards_v2.jsonl", "interaction_cards_v2.jsonl"):
    for line in (snapshot / filename).read_text(encoding="utf-8").splitlines():
        item = json.loads(line); rows.append((str(item.get("source") or filename), str(item.get("chunk_id") or len(rows)), str(item.get("content") or ""), Jsonb(clean_json(dict(item.get("metadata") or {})))))
started = time.perf_counter()
with connect() as conn:
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS rag_documents_bm25")
        cur.execute("CREATE TABLE rag_documents_bm25 (id BIGSERIAL PRIMARY KEY, source TEXT NOT NULL, chunk_id TEXT NOT NULL, content TEXT NOT NULL, metadata JSONB NOT NULL)")
        with cur.copy("COPY rag_documents_bm25 (source, chunk_id, content, metadata) FROM STDIN") as copy:
            for row in rows: copy.write_row(row)
        cur.execute("CREATE INDEX rag_documents_bm25_search_idx ON rag_documents_bm25 USING bm25 (id, content, metadata) WITH (key_field='id')")
    conn.commit()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("VACUUM ANALYZE rag_documents_bm25")
index_ms = round((time.perf_counter() - started) * 1000, 2)
all_cards = []
for line in (snapshot / "interaction_cards_v2.jsonl").read_text(encoding="utf-8").splitlines():
    row = json.loads(line); f = fields(str(row.get("content") or "")); meta = row.get("metadata") or {}
    iid = str(meta.get("interaction_id") or f.get("Interaction ID") or "").strip()
    if iid: all_cards.append((row, str(f.get("Canonical Name") or "").strip(), str(f.get("Organism") or "").strip(), str(f.get("Scaffold Type") or "").strip()))
counts = {}
for _, canonical, organism, _ in all_cards:
    if canonical and organism: counts[(canonical, organism)] = counts.get((canonical, organism), 0) + 1
cards = [item for item in all_cards if item[1] and item[2] and counts[(item[1], item[2])] == 1]
details = []
with connect() as conn:
    with conn.cursor() as cur:
        for row, canonical, organism, scaffold in cards:
            query = f"Locate the evidence card for {canonical} from {organism}" + (f" with a {scaffold} scaffold" if scaffold else "") + "."
            query = re.sub(r"[^A-Za-z0-9]+", " ", query).strip()
            started = time.perf_counter(); cur.execute("SELECT source, chunk_id, pdb.score(id) FROM rag_documents_bm25 WHERE content @@@ %s ORDER BY pdb.score(id) DESC, source, chunk_id LIMIT 8", (query,)); result = cur.fetchall(); latency = round((time.perf_counter() - started) * 1000, 2)
            expected = (str(row.get("source") or ""), str(row.get("chunk_id") or "")); rank = next((i for i, item in enumerate(result, 1) if (str(item[0]), str(item[1])) == expected), None)
            details.append({"query": query, "expected": expected, "returned": [{"source": x[0], "chunk_id": x[1], "score": float(x[2] or 0)} for x in result], "rank": rank, "recall_at_5": bool(rank and rank <= 5), "rr_at_5": round(1 / rank, 6) if rank and rank <= 5 else 0.0, "latency_ms": latency})
latencies = sorted(x["latency_ms"] for x in details)
summary = {"evaluation_type": "natural_entity_challenge", "backend": "ParadeDB pg_search BM25", "extension": "pg_search", "document_rows": len(rows), "interaction_cards": len(all_cards), "queries": len(details), "ingest_and_index_ms": index_ms, "recall_at_5": round(sum(x["recall_at_5"] for x in details) / len(details), 6) if details else 0.0, "mrr_at_5": round(sum(x["rr_at_5"] for x in details) / len(details), 6) if details else 0.0, "mean_retrieval_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0, "p95_retrieval_latency_ms": latencies[max(0, int(len(latencies) * .95) - 1)] if latencies else 0.0}
(run_dir / "paradedb_bm25_formal_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
(run_dir / "paradedb_bm25_formal_details.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in details), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False))
PY
cat "$RUN_DIR/paradedb_bm25_formal_summary.json"
