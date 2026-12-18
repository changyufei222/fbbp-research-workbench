#!/bin/bash
#SBATCH -J fbbp_vllm_smoke
#SBATCH -p gpu_4090
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --gpus=1
#SBATCH --cpus-per-task=6
#SBATCH -t 00:30:00
#SBATCH -o logs/fbbp_vllm_smoke_%j.out
#SBATCH -e logs/fbbp_vllm_smoke_%j.err

# A standalone CUDA-node acceptance test for the FBBP OpenAI-compatible model
# endpoint.  The model and Python environment are pre-staged on the cluster
# login filesystem because compute nodes do not have outbound network access.
set -euo pipefail

REMOTE_ROOT="${REMOTE_ROOT:-/data/run01/<cluster_user>/fbbp_agent_vllm_smoke_20260815}"
ENV="${VLLM_ENV:-/data/run01/<cluster_user>/vllm_smoke/env310}"
MODEL_DIR="${MODEL_DIR:-/data/run01/<cluster_user>/vllm_smoke/models/Qwen2.5-0.5B-Instruct}"
SERVED_MODEL="${SERVED_MODEL:-qwen2.5-0.5b-instruct}"
PORT="$((18000 + SLURM_JOB_ID % 1000))"
RUN_DIR="$REMOTE_ROOT/runs/vllm_openai_${SLURM_JOB_ID}"

mkdir -p "$RUN_DIR"
export RUN_DIR SERVED_MODEL PORT
export LD_LIBRARY_PATH="$ENV/lib:/data/apps_4090/miniforge3/24.1.2/lib:${LD_LIBRARY_PATH:-}"
export no_proxy=127.0.0.1,localhost
export NO_PROXY=127.0.0.1,localhost

nvidia-smi > "$RUN_DIR/nvidia_smi_before.txt"
"$ENV/bin/python" - <<'PY' > "$RUN_DIR/runtime.json"
import json
import sys
import torch
import vllm

print(json.dumps({
    "python": sys.version,
    "torch": torch.__version__,
    "vllm": vllm.__version__,
    "cuda_available": torch.cuda.is_available(),
    "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
}, ensure_ascii=False, indent=2))
PY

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
echo "$SERVER_PID" > "$RUN_DIR/server.pid"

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
client = requests.Session()
client.trust_env = False
last_error = ""
for _ in range(90):
    try:
        health = client.get(f"http://127.0.0.1:{port}/health", timeout=3)
        models = client.get(f"http://127.0.0.1:{port}/v1/models", timeout=3)
        if health.status_code == 200 and models.status_code == 200:
            (run_dir / "models.json").write_text(models.text, encoding="utf-8")
            (run_dir / "readiness.json").write_text(json.dumps({
                "health_status": health.status_code,
                "models_status": models.status_code,
                "ready": True,
            }, indent=2), encoding="utf-8")
            raise SystemExit(0)
        last_error = f"health={health.status_code}, models={models.status_code}"
    except Exception as exc:
        last_error = repr(exc)
    time.sleep(5)
(run_dir / "readiness_error.txt").write_text(last_error, encoding="utf-8")
raise SystemExit("vLLM server did not become ready")
PY

"$ENV/bin/python" - <<'PY'
import concurrent.futures
import json
import math
import os
import statistics
import time
from pathlib import Path

import requests

run_dir = Path(os.environ["RUN_DIR"])
port = os.environ["PORT"]
model = os.environ["SERVED_MODEL"]
url = f"http://127.0.0.1:{port}/v1/chat/completions"
prompts = [
    "用两句话解释 RAG 中 evidence bundle 的作用。",
    "List three responsibilities of an agent orchestrator.",
    "输出 JSON，键为 status 和 reason，说明检索证据不足时的处理。",
    "Explain why a reranker is applied after candidate retrieval.",
    "简述 MCP 工具调用记录中需要保存的字段。",
]

def client():
    session = requests.Session()
    session.trust_env = False
    return session

def regular_request(index, phase):
    started = time.perf_counter()
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompts[index % len(prompts)]}],
        "temperature": 0,
        "max_tokens": 64,
    }
    row = {"phase": phase, "index": index, "ok": False}
    try:
        response = client().post(url, json=payload, timeout=120)
        latency = time.perf_counter() - started
        response.raise_for_status()
        data = response.json()
        usage = data.get("usage") or {}
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        row.update({
            "ok": True,
            "latency_ms": latency * 1000,
            "prompt_tokens": usage.get("prompt_tokens", 0) or 0,
            "completion_tokens": usage.get("completion_tokens", 0) or 0,
            "total_tokens": usage.get("total_tokens", 0) or 0,
            "response_chars": len(content),
        })
    except Exception as exc:
        row.update({"latency_ms": (time.perf_counter() - started) * 1000, "error": repr(exc)})
    return row

def streaming_probe(index):
    started = time.perf_counter()
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompts[index % len(prompts)]}],
        "temperature": 0,
        "max_tokens": 32,
        "stream": True,
    }
    row = {"phase": "ttft_probe", "index": index, "ok": False}
    try:
        response = client().post(url, json=payload, timeout=120, stream=True)
        response.raise_for_status()
        first_token_at = None
        chunks = 0
        for line in response.iter_lines(decode_unicode=True):
            if line and line.startswith("data: ") and line != "data: [DONE]":
                chunks += 1
                if first_token_at is None:
                    first_token_at = time.perf_counter()
        row.update({
            "ok": first_token_at is not None,
            "ttft_ms": ((first_token_at or time.perf_counter()) - started) * 1000,
            "latency_ms": (time.perf_counter() - started) * 1000,
            "stream_chunks": chunks,
        })
    except Exception as exc:
        row.update({"latency_ms": (time.perf_counter() - started) * 1000, "error": repr(exc)})
    return row

# One warmup prevents model-load and CUDA graph initialization from polluting
# the measured request distribution.
warmup = regular_request(0, "warmup")

rows = []
serial_started = time.perf_counter()
for index in range(20):
    rows.append(regular_request(index, "serial"))
serial_wall_s = time.perf_counter() - serial_started

concurrent_started = time.perf_counter()
for batch in range(4):
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(regular_request, batch * 5 + offset, f"concurrent_{batch + 1}") for offset in range(5)]
        rows.extend(future.result() for future in futures)
concurrent_wall_s = time.perf_counter() - concurrent_started

ttft_rows = [streaming_probe(index) for index in range(5)]

def percentile(values, value):
    if not values:
        return None
    values = sorted(values)
    rank = (len(values) - 1) * value / 100
    lower, upper = math.floor(rank), math.ceil(rank)
    return values[lower] if lower == upper else values[lower] * (upper - rank) + values[upper] * (rank - lower)

successful = [row for row in rows if row["ok"]]
latencies = [row["latency_ms"] for row in successful]
ttfts = [row["ttft_ms"] for row in ttft_rows if row["ok"]]
completion_tokens = sum(row.get("completion_tokens", 0) for row in successful)
total_wall_s = serial_wall_s + concurrent_wall_s
summary = {
    "endpoint": url,
    "model": model,
    "warmup_ok": warmup["ok"],
    "measured_requests": len(rows),
    "successful_requests": len(successful),
    "failed_requests": len(rows) - len(successful),
    "serial_requests": 20,
    "concurrent_batches": 4,
    "requests_per_concurrent_batch": 5,
    "p50_latency_ms": percentile(latencies, 50),
    "p95_latency_ms": percentile(latencies, 95),
    "p50_ttft_ms": percentile(ttfts, 50),
    "p95_ttft_ms": percentile(ttfts, 95),
    "completion_tokens": completion_tokens,
    "measured_wall_s": total_wall_s,
    "completion_tokens_per_s": completion_tokens / total_wall_s if total_wall_s else 0,
    "acceptance_passed": len(successful) == 40 and len(ttfts) == 5,
}

with (run_dir / "requests.jsonl").open("w", encoding="utf-8") as handle:
    handle.write(json.dumps(warmup, ensure_ascii=False) + "\n")
    for row in rows + ttft_rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
(run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
with (run_dir / "report.md").open("w", encoding="utf-8") as handle:
    handle.write("# FBBP vLLM OpenAI-Compatible Serving Smoke\n\n")
    handle.write("| Metric | Value |\n|---|---:|\n")
    for key, value in summary.items():
        handle.write(f"| {key} | {value} |\n")
print(json.dumps(summary, ensure_ascii=False, indent=2))
if not summary["acceptance_passed"]:
    raise SystemExit("serving acceptance failed")
PY

nvidia-smi > "$RUN_DIR/nvidia_smi_after.txt"
printf '%s\n' "$RUN_DIR" > "$REMOTE_ROOT/latest_run.txt"
cat "$RUN_DIR/report.md"
