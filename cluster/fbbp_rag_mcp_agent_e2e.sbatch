#!/bin/bash
#SBATCH -J fbbp_rag_mcp_e2e
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 02:00:00
#SBATCH -o logs/fbbp_rag_mcp_e2e_%j.out
#SBATCH -e logs/fbbp_rag_mcp_e2e_%j.err

set -euo pipefail

ROOT="${FBBP_CLUSTER_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
APP="$ROOT/app"
RAG_SRC="$APP/llm-rag-knowledge-base/src"
MCP_SRC="$APP/fbbp-mcp-rag-server/src"
PY="$ROOT/../vllm_smoke/env310/bin/python"
PG_IMAGE="$ROOT/images/pgvector-0.8.2-pg16.sif"
MODEL_DIR="$ROOT/../vllm_smoke/models/Qwen2.5-1.5B-Instruct"
RUN_DIR="$ROOT/runs/rag_mcp_agent_e2e_${SLURM_JOB_ID}"
PG_PORT="$((15432 + SLURM_JOB_ID % 1000))"
GATEWAY_PORT="$((18001 + SLURM_JOB_ID % 500))"
LLM_PORT="$((20001 + SLURM_JOB_ID % 500))"
PG_PASSWORD="ragkb"

mkdir -p "$RUN_DIR/pgdata" "$RUN_DIR/pgsocket" "$RUN_DIR/logs"
source /etc/profile.d/modules.sh 2>/dev/null || source /usr/share/Modules/init/bash 2>/dev/null || true
module load apptainer/1.2.4
export APPTAINER_CACHEDIR="$ROOT/apptainer_cache"
export APPTAINER_TMPDIR="$ROOT/tmp"
export LD_LIBRARY_PATH="/data/apps_4090/miniforge3/24.1.2/lib:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="$MCP_SRC:$RAG_SRC:$ROOT/cluster:${PYTHONPATH:-}"
export PGHOST=127.0.0.1 PGPORT="$PG_PORT" PGDATABASE=ragkb PGUSER=ragkb PGPASSWORD="$PG_PASSWORD"
export PGTABLE=rag_documents_bge_m3
export EMBEDDING_PROVIDER=local_hash EMBEDDING_MODEL=local_hash EMBEDDING_DIM=1024
export BGE_M3_USE_FP16=0
export RETRIEVAL_STRATEGY=rrf_hybrid LEXICAL_BACKEND=fts RERANKER_ENABLED=0
export ANSWER_MODE=extractive FBBP_MCP_DEFAULT_ANSWER_MODE=extractive
export FBBP_FORMAL_QUERY_GATEWAY_URL="http://127.0.0.1:${GATEWAY_PORT}/api/fbbp/formal-search"
export FBBP_FORMAL_QUERY_GATEWAY_TIMEOUT_SECONDS=120

cleanup() {
  kill "${MCP_PID:-}" "${GATEWAY_PID:-}" "${VLLM_PID:-}" "${PG_PID:-}" 2>/dev/null || true
}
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

"$PY" - <<'PY' > "$RUN_DIR/import_result.json"
import json
import os
from pathlib import Path

from ragkb.config import Settings
from ragkb.ingest.pipeline import run_ingest
from ragkb.storage.pgvector_store import ensure_schema, reset_table

root = Path(os.environ["APP"] if "APP" in os.environ else "/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815/app")
snapshot = root / "fbbp-mcp-rag-server" / "formal_snapshots" / "fbbp_private_v2026_04"
settings = Settings()
reset_table(settings)
ensure_schema(settings)
files = [
    snapshot / "raw_records.jsonl",
    snapshot / "protein_cards_v2.jsonl",
    snapshot / "interaction_cards_v2.jsonl",
]
counts = {}
for path in files:
    counts[path.name] = run_ingest(
        str(path), settings=settings, chunk_size=800, chunk_overlap=120, batch_size=128
    )
print(json.dumps({"snapshot": str(snapshot), "files": counts, "total": sum(counts.values())}, ensure_ascii=False))
PY

"$PY" - <<'PY' > "$RUN_DIR/db_summary.json"
import json
import os
import psycopg

with psycopg.connect(host=os.environ["PGHOST"], port=os.environ["PGPORT"], dbname="ragkb", user="ragkb", password="ragkb") as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM rag_documents_bge_m3")
        total = cur.fetchone()[0]
        cur.execute("SELECT metadata->>'record_type', count(*) FROM rag_documents_bge_m3 GROUP BY 1 ORDER BY 1")
        types = [{"record_type": row[0], "count": row[1]} for row in cur.fetchall()]
        cur.execute("SELECT indexname FROM pg_indexes WHERE tablename='rag_documents_bge_m3' ORDER BY indexname")
        indexes = [row[0] for row in cur.fetchall()]
print(json.dumps({"row_count": total, "record_types": types, "indexes": indexes}, ensure_ascii=False))
PY

APP="$APP" "$PY" -m uvicorn fbbp_formal_gateway:app --host 127.0.0.1 --port "$GATEWAY_PORT" \
  > "$RUN_DIR/logs/gateway.log" 2>&1 &
GATEWAY_PID=$!
"$PY" -m vllm.entrypoints.openai.api_server --model "$MODEL_DIR" \
  --served-model-name qwen2.5-1.5b-instruct --host 127.0.0.1 --port "$LLM_PORT" \
  --dtype auto --max-model-len 2048 --gpu-memory-utilization 0.70 \
  > "$RUN_DIR/logs/vllm.log" 2>&1 &
VLLM_PID=$!

for _ in $(seq 1 90); do
  if "$PY" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${GATEWAY_PORT}/health', timeout=3).read()" >/dev/null 2>&1; then break; fi
  sleep 2
done
for _ in $(seq 1 120); do
  if "$PY" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${LLM_PORT}/health', timeout=3).read()" >/dev/null 2>&1; then break; fi
  sleep 2
done

LLM_PORT="$LLM_PORT" MCP_SERVER_PY="$PY" "$PY" - <<'PY' > "$RUN_DIR/agent_report.json"
import asyncio
import json
import os
import re
import urllib.request

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def main():
    params = StdioServerParameters(
        command=os.environ["MCP_SERVER_PY"],
        args=["-m", "fbbp_mcp_server.server", "--transport", "stdio"],
        env=os.environ.copy(),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            types = await session.call_tool("list_record_types", arguments={"limit": 20})
            search = await session.call_tool(
                "search_knowledge",
                arguments={
                    "query": "interaction evidence and target for Adnectin",
                    "top_k": 5,
                    "include_answer": False,
                    "include_evidence": True,
                },
            )
            def decode(result):
                for item in result.content:
                    if getattr(item, "text", None):
                        try:
                            return json.loads(item.text)
                        except Exception:
                            return {"text": item.text}
                return {"content": str(result.content)}
            types_data = decode(types)
            search_data = decode(search)
    result = search_data.get("result") or {}
    rows = result.get("results") or []
    evidence = result.get("evidence") or {}
    evidence_catalog = [
        {
            "evidence_id": f"E{index}",
            "source": row.get("source"),
            "chunk_id": row.get("chunk_id"),
            "text": (row.get("excerpt") or row.get("content", ""))[:700],
        }
        for index, row in enumerate(rows[:5], start=1)
    ]
    allowed_ids = [item["evidence_id"] for item in evidence_catalog]
    prompt = """You are the Reporter agent in an evidence-gated biomedical research workflow.
Return one JSON object with no Markdown fences. Use only the evidence catalog.
Each claim must state only facts supported by its evidence_ids. Use one to three concise Chinese claims.
Set abstain=true and claims=[] when the catalog cannot support a factual answer.
unsupported_claims lists any requested information that lacks evidence.
Do not invent source identifiers, targets, mechanisms, or citations.

Research query: interaction evidence and target for Adnectin
Evidence catalog:
""" + json.dumps(evidence_catalog, ensure_ascii=False)
    schema = {
        "type": "object",
        "properties": {
            "claims": {
                "type": "array",
                "minItems": 0,
                "maxItems": 3,
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "evidence_ids": {
                            "type": "array",
                            "minItems": 1,
                            "items": {"type": "string", "enum": allowed_ids},
                        },
                    },
                    "required": ["text", "evidence_ids"],
                    "additionalProperties": False,
                },
            },
            "abstain": {"type": "boolean"},
            "unsupported_claims": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["claims", "abstain", "unsupported_claims"],
        "additionalProperties": False,
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{os.environ['LLM_PORT']}/v1/chat/completions",
        data=json.dumps({
            "model": "qwen2.5-1.5b-instruct",
            "messages": [
                {"role": "system", "content": "Return strict JSON for evidence-grounded research reports."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 320,
            "guided_json": schema,
        }, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as response:
        llm = json.loads(response.read().decode())
    raw_content = llm["choices"][0]["message"]["content"].strip()
    parsed = None
    parse_error = None
    try:
        parsed = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_content, flags=re.IGNORECASE))
    except Exception as exc:
        parse_error = repr(exc)
    claims = (parsed or {}).get("claims")
    valid_claims = [item for item in claims if isinstance(item, dict)] if isinstance(claims, list) else []
    claim_ids = [
        {str(evidence_id) for evidence_id in item.get("evidence_ids", [])}
        for item in valid_claims
        if isinstance(item.get("evidence_ids"), list) and str(item.get("text") or "").strip()
    ]
    expected_ids = set(allowed_ids)
    linked_ids = set().union(*claim_ids) if claim_ids else set()
    citation_contract = {
        "json_parseable": parsed is not None,
        "exact_schema": set(parsed or {}) == {"claims", "abstain", "unsupported_claims"},
        "claims_are_bounded": len(valid_claims) <= 3,
        "every_claim_has_known_evidence": len(claim_ids) == len(valid_claims) and all(ids and ids.issubset(expected_ids) for ids in claim_ids),
        "abstain_is_boolean": isinstance((parsed or {}).get("abstain"), bool),
        "unsupported_claims_is_list": isinstance((parsed or {}).get("unsupported_claims"), list),
    }
    if isinstance((parsed or {}).get("abstain"), bool) and parsed["abstain"]:
        citation_contract["abstention_shape_valid"] = len(valid_claims) == 0
    else:
        citation_contract["abstention_shape_valid"] = len(valid_claims) >= 1
    citation_contract["passed"] = all(citation_contract.values())
    rendered_report = None
    if citation_contract["passed"] and parsed and not parsed["abstain"]:
        rendered_report = "\n".join(
            f"{item['text'].strip()} " + " ".join(f"[{evidence_id}]" for evidence_id in item["evidence_ids"])
            for item in valid_claims
        )
        rendered_ids = set(re.findall(r"\[(E\d+)\]", rendered_report))
        citation_contract["rendered_citations_are_whitelisted"] = rendered_ids.issubset(expected_ids)
        citation_contract["rendered_citation_count"] = len(rendered_ids)
        citation_contract["passed"] = citation_contract["passed"] and citation_contract["rendered_citations_are_whitelisted"]
    if citation_contract["passed"] and parsed and parsed["abstain"]:
        status = "accepted_abstention"
    elif citation_contract["passed"]:
        status = "accepted"
    else:
        status = "abstained_contract_failure"
    print(json.dumps({
        "mcp_transport": "stdio",
        "tools": ["list_record_types", "search_knowledge"],
        "record_types": types_data,
        "retrieval": {
            "result_count": result.get("result_count"),
            "evidence_count": len(evidence_catalog),
            "provenance": search_data.get("provenance"),
            "evidence": evidence,
        },
        "evidence_catalog": evidence_catalog,
        "report_status": status,
        "raw_model_output": raw_content,
        "parsed_model_output": parsed,
        "parse_error": parse_error,
        "citation_contract": citation_contract,
        "report": rendered_report,
    }, ensure_ascii=False))


asyncio.run(main())
PY

printf '{"job_id":"%s","pg_port":%s,"gateway_port":%s,"mcp_transport":"stdio","llm_port":%s,"status":"completed"}\n' \
  "$SLURM_JOB_ID" "$PG_PORT" "$GATEWAY_PORT" "$LLM_PORT" > "$RUN_DIR/summary.json"
cat "$RUN_DIR/summary.json"
cat "$RUN_DIR/import_result.json"
cat "$RUN_DIR/db_summary.json"
cat "$RUN_DIR/agent_report.json"
