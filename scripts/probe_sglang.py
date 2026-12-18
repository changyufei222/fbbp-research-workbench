from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path


def probe_sglang(model: str, endpoint: str | None = None) -> dict[str, object]:
    executable = shutil.which("sglang")
    if executable is None:
        return {"status": "unavailable", "reason": "sglang_cli_not_found", "model": model, "endpoint": endpoint}
    command = [executable, "--help"]
    started = time.perf_counter()
    completed = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    return {
        "status": "installed" if completed.returncode == 0 else "error",
        "model": model,
        "endpoint": endpoint,
        "returncode": completed.returncode,
        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
        "help_preview": completed.stdout[:500],
        "stderr_preview": completed.stderr[:500],
        "next_step": "Start an OpenAI-compatible runtime with the same model and prompt/concurrency manifest used by vLLM.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Probe SGLang availability without starting a model server")
    parser.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    parser.add_argument("--endpoint")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    payload = probe_sglang(args.model, args.endpoint)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
