#!/bin/bash
#SBATCH -J fbbp_reporter_smoke
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 00:20:00
#SBATCH -o logs/fbbp_reporter_smoke_%j.out
#SBATCH -e logs/fbbp_reporter_smoke_%j.err

# This job validates the FBBP Reporter stage against a CUDA-hosted,
# OpenAI-compatible vLLM endpoint.  The evidence bundle is intentionally
# explicit: retrieval, PostgreSQL, and MCP services remain separate services
# and are not represented as having been deployed by this smoke test.
set -euo pipefail

REMOTE_ROOT="${REMOTE_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
ENV="${VLLM_ENV:-/data/run01/<cluster_user>/vllm_smoke/env310}"
MODEL_DIR="${MODEL_DIR:-/data/run01/<cluster_user>/vllm_smoke/models/Qwen2.5-1.5B-Instruct}"
SERVED_MODEL="${SERVED_MODEL:-qwen2.5-1.5b-instruct}"
PORT="$((19000 + SLURM_JOB_ID % 1000))"
RUN_DIR="$REMOTE_ROOT/runs/fbbp_reporter_contract_${SLURM_JOB_ID}"

mkdir -p "$RUN_DIR"
export RUN_DIR SERVED_MODEL PORT
export LD_LIBRARY_PATH="$ENV/lib:/data/apps_4090/miniforge3/24.1.2/lib:${LD_LIBRARY_PATH:-}"
export no_proxy=127.0.0.1,localhost
export NO_PROXY=127.0.0.1,localhost

nvidia-smi > "$RUN_DIR/nvidia_smi.txt"
"$ENV/bin/python" -m vllm.entrypoints.openai.api_server \
  --model "$MODEL_DIR" \
  --served-model-name "$SERVED_MODEL" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --dtype auto \
  --max-model-len 2048 \
  --gpu-memory-utilization 0.70 \
  > "$RUN_DIR/server.log" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  wait "$SERVER_PID" 2>/dev/null || true
}
trap cleanup EXIT

"$ENV/bin/python" - <<'PY'
import json
import os
import time
from pathlib import Path

import requests

run_dir = Path(os.environ["RUN_DIR"])
port = os.environ["PORT"]
session = requests.Session()
session.trust_env = False
last_error = ""
for _ in range(90):
    try:
        response = session.get(f"http://127.0.0.1:{port}/health", timeout=3)
        if response.status_code == 200:
            raise SystemExit(0)
        last_error = f"health={response.status_code}"
    except SystemExit:
        raise
    except Exception as exc:
        last_error = repr(exc)
    time.sleep(5)
(run_dir / "readiness_error.txt").write_text(last_error, encoding="utf-8")
raise SystemExit("vLLM reporter endpoint did not become ready")
PY

"$ENV/bin/python" - <<'PY'
import json
import os
import re
import time
from pathlib import Path

import requests

run_dir = Path(os.environ["RUN_DIR"])
port = os.environ["PORT"]
model = os.environ["SERVED_MODEL"]
case = {
    "research_case_id": "fbbp_vllm_claim_evidence_contract_v2",
    "query": "Summarize the evidence-backed state of the FBBP serving and execution trace validation.",
    "execution_trace": {
        "trace_id": "hpc-vllm-reporter-contract",
        "stages": [
            {"name": "retrieve", "status": "completed", "artifact": "evidence_bundle"},
            {"name": "verify_evidence", "status": "completed", "artifact": "evidence_bundle"},
            {"name": "report", "status": "running", "artifact": "model_response"},
        ],
    },
    "evidence_bundle": [
        {
            "evidence_id": "E1",
            "source": "FBBP control-plane execution contract",
            "text": "A research execution trace records the research case, stage status, tool artifacts, and a trace identifier for replay and audit.",
        },
        {
            "evidence_id": "E2",
            "source": "HPC vLLM serving smoke job 5415887",
            "text": "The OpenAI-compatible Qwen2.5-0.5B service completed 40 of 40 measured requests and 5 of 5 TTFT probes on an NVIDIA RTX 4090.",
        },
    ],
}
(run_dir / "research_case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")

prompt = """You are the Reporter agent in an evidence-gated FBBP research workflow.
Use only the supplied evidence bundle. Return one JSON object and no Markdown fences.
The object must contain exactly these keys:
- claims: exactly two objects with text and evidence_ids fields; use E1 for one claim and E2 for one claim
- abstain: boolean
- unsupported_claims: list
Each claim must use one or more supplied evidence IDs and must not add facts beyond its linked evidence.
Do not infer model quality, database deployment, or MCP availability beyond the evidence.

Research case:
""" + json.dumps(case, ensure_ascii=False)

session = requests.Session()
session.trust_env = False
started = time.perf_counter()
response = session.post(
    f"http://127.0.0.1:{port}/v1/chat/completions",
    json={
        "model": model,
        "messages": [
            {"role": "system", "content": "You produce strict JSON for evidence-grounded research reports."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": 256,
        "guided_json": {
            "type": "object",
            "properties": {
                "claims": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 2,
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string"},
                            "evidence_ids": {
                                "type": "array",
                                "minItems": 1,
                                "items": {"type": "string", "enum": ["E1", "E2"]},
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
        },
    },
    timeout=120,
)
latency_ms = (time.perf_counter() - started) * 1000
response.raise_for_status()
payload = response.json()
content = (payload.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
(run_dir / "openai_response.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

def parse_json(text):
    candidate = re.sub(r"^```(?:json)?\\s*|\\s*```$", "", text.strip(), flags=re.IGNORECASE)
    return json.loads(candidate)

parsed = None
parse_error = None
try:
    parsed = parse_json(content)
except Exception as exc:
    parse_error = repr(exc)

expected_ids = {item["evidence_id"] for item in case["evidence_bundle"]}
claims = (parsed or {}).get("claims")
valid_claims = [item for item in claims if isinstance(item, dict)] if isinstance(claims, list) else []
claim_ids = [
    {str(evidence_id) for evidence_id in item.get("evidence_ids", [])}
    for item in valid_claims
    if isinstance(item.get("evidence_ids"), list) and str(item.get("text") or "").strip()
]
linked_ids = set().union(*claim_ids) if claim_ids else set()
rendered_answer = "\n".join(
    f"{item['text'].strip()} " + " ".join(f"[{evidence_id}]" for evidence_id in item["evidence_ids"])
    for item in valid_claims
    if isinstance(item.get("evidence_ids"), list) and str(item.get("text") or "").strip()
)
unsupported = (parsed or {}).get("unsupported_claims")
verification = {
    "json_parseable": parsed is not None,
    "exact_schema": set(parsed or {}) == {"claims", "abstain", "unsupported_claims"},
    "two_claims_returned": len(valid_claims) == 2,
    "every_claim_has_known_evidence": len(claim_ids) == len(valid_claims) and all(ids and ids.issubset(expected_ids) for ids in claim_ids),
    "both_evidence_ids_linked": linked_ids == expected_ids,
    "rendered_answer_has_inline_citations": expected_ids.issubset(set(re.findall(r"\[(E\d+)\]", rendered_answer))),
    "unsupported_claims_is_list": isinstance(unsupported, list),
    "request_latency_ms": latency_ms,
}
verification["passed"] = all(value for key, value in verification.items() if key not in {"request_latency_ms", "passed"})
result = {
    "case": case,
    "model": model,
    "raw_content": content,
    "parsed_response": parsed,
    "rendered_answer": rendered_answer,
    "parse_error": parse_error,
    "verification": verification,
}
(run_dir / "reporter_contract_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
with (run_dir / "report.md").open("w", encoding="utf-8") as handle:
    handle.write("# FBBP Evidence-to-Reporter Contract Smoke\\n\\n")
    handle.write(f"- Model: `{model}`\\n")
    handle.write(f"- Request latency: `{latency_ms:.2f} ms`\\n")
    handle.write(f"- Acceptance passed: `{verification['passed']}`\\n")
    handle.write("- Scope: supplied evidence bundle -> vLLM Reporter -> JSON/citation verification.\\n")
    handle.write("- Excluded services: live RAG retrieval, PostgreSQL, MCP transport, and A2A gateway.\\n\\n")
    handle.write("## Rendered Answer\\n\\n" + rendered_answer + "\\n\\n")
    handle.write("## Model output\\n\\n```json\\n" + content + "\\n```\\n")
print(json.dumps(verification, ensure_ascii=False, indent=2))
if not verification["passed"]:
    raise SystemExit("Reporter contract acceptance failed")
PY

printf '%s\n' "$RUN_DIR" > "$REMOTE_ROOT/latest_reporter_contract_run.txt"
cat "$RUN_DIR/report.md"
