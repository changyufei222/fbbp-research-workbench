"""Small OpenAI-compatible serving smoke and latency benchmark.

The client deliberately uses the Python standard library so it can run on a
Windows control machine as well as a Linux GPU node. It never prints API keys.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


@dataclass
class ProbeResult:
    ok: bool
    status_code: int | None
    latency_ms: float
    error: str | None = None
    payload: dict[str, Any] | None = None


def _post_json(url: str, payload: dict[str, Any], *, timeout: float) -> ProbeResult:
    started = time.perf_counter()
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            parsed = json.loads(body) if body else {}
            return ProbeResult(True, response.status, (time.perf_counter() - started) * 1000, payload=parsed if isinstance(parsed, dict) else {})
    except HTTPError as exc:
        return ProbeResult(False, exc.code, (time.perf_counter() - started) * 1000, error=f"http_{exc.code}")
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return ProbeResult(False, None, (time.perf_counter() - started) * 1000, error=type(exc).__name__)


def _get_json(url: str, *, timeout: float) -> ProbeResult:
    started = time.perf_counter()
    try:
        with urlopen(Request(url, method="GET"), timeout=timeout) as response:
            body = response.read().decode("utf-8")
            parsed = json.loads(body) if body else {}
            return ProbeResult(True, response.status, (time.perf_counter() - started) * 1000, payload=parsed if isinstance(parsed, dict) else {})
    except HTTPError as exc:
        return ProbeResult(False, exc.code, (time.perf_counter() - started) * 1000, error=f"http_{exc.code}")
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return ProbeResult(False, None, (time.perf_counter() - started) * 1000, error=type(exc).__name__)


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((percentile / 100) * (len(ordered) - 1)))))
    return round(ordered[index], 3)


def run_smoke(
    *,
    endpoint: str,
    model: str,
    requests: int = 5,
    concurrency: int = 1,
    timeout: float = 30.0,
    prompt: str = "Return the word READY as JSON.",
) -> dict[str, Any]:
    base = endpoint.rstrip("/")
    health = _get_json(f"{base}/v1/models", timeout=timeout)
    if not health.ok:
        return {
            "harness": "fbbp.model-serving-smoke.v1",
            "status": "skipped_endpoint_unavailable",
            "endpoint": base,
            "model": model,
            "health": {"ok": False, "status_code": health.status_code, "error": health.error},
            "requests": requests,
            "successful_requests": 0,
            "failure_rate": 1.0 if requests else 0.0,
            "latency_ms": {"p50": None, "p95": None, "mean": None},
        }

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": 16,
        "stream": False,
    }
    results: list[ProbeResult] = []
    with ThreadPoolExecutor(max_workers=max(1, min(concurrency, requests or 1))) as pool:
        futures = [pool.submit(_post_json, f"{base}/v1/chat/completions", payload, timeout=timeout) for _ in range(max(0, requests))]
        for future in as_completed(futures):
            results.append(future.result())
    successes = [item for item in results if item.ok]
    latencies = [item.latency_ms for item in results]
    return {
        "harness": "fbbp.model-serving-smoke.v1",
        "status": "passed" if len(successes) == requests else "completed_with_errors",
        "endpoint": base,
        "model": model,
        "health": {"ok": health.ok, "status_code": health.status_code},
        "requests": requests,
        "successful_requests": len(successes),
        "failure_rate": round((requests - len(successes)) / requests, 6) if requests else 0.0,
        "latency_ms": {
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "mean": round(statistics.fmean(latencies), 3) if latencies else None,
        },
        "errors": [item.error for item in results if item.error][:10],
        "ttft_ms": None,
        "ttft_note": "stream=false smoke; use a streaming probe for token-level TTFT",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe and benchmark an OpenAI-compatible model server")
    parser.add_argument("--endpoint", default=os.getenv("FBBP_MODEL_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--model", default=os.getenv("FBBP_MODEL_NAME", ""))
    parser.add_argument("--requests", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--output", type=os.path.abspath)
    parser.add_argument("--require", action="store_true", help="return non-zero when the endpoint is unavailable or requests fail")
    args = parser.parse_args()
    result = run_smoke(endpoint=args.endpoint, model=args.model, requests=args.requests, concurrency=args.concurrency, timeout=args.timeout)
    if args.output:
        path = os.path.abspath(args.output)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not args.require or result["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
