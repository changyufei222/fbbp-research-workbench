from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.agent_registry import default_agent_registry
from control_plane.langgraph_workflow import run_research_graph
from control_plane.orchestrator import Orchestrator, OrchestratorConfig
from control_plane.production_adapters import production_agent_registry


BENCHMARK_VERSION = "fbbp.agent-e2e.v1"


def _load_cases(path: Path) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError(f"benchmark case file is empty: {path}")
    seen_ids: set[str] = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValueError(f"case {index} must be an object")
        case_id = str(row.get("id") or "").strip()
        query = str(row.get("query") or "").strip()
        if not case_id or not query:
            raise ValueError(f"case {index} requires id and query")
        if case_id in seen_ids:
            raise ValueError(f"duplicate benchmark case id: {case_id}")
        seen_ids.add(case_id)
    return rows


def _percentile_95(values: list[float]) -> float:
    if not values:
        return 0.0
    # Nearest-rank percentile avoids understating tail latency on small suites.
    rank = math.ceil(len(values) * 0.95)
    return sorted(values)[rank - 1]


def _expected_statuses(case: dict[str, Any]) -> set[str]:
    values = case.get("expected_statuses")
    if values is None:
        return set()
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise ValueError(f"case {case['id']} expected_statuses must be an array of strings")
    return set(values)


def _evaluate_case(case: dict[str, Any], state: dict[str, Any], error: str | None) -> tuple[bool, list[str]]:
    if error:
        return False, ["runner_error"]

    failures: list[str] = []
    expected_statuses = _expected_statuses(case)
    status = str(state.get("status") or "failed")
    if expected_statuses and status not in expected_statuses:
        failures.append(f"unexpected_status:{status}")

    verification = state.get("verification") or {}
    expected_refusal = case.get("expect_refusal")
    if case.get("require_verification"):
        verification_satisfied = bool(verification.get("passed"))
        if expected_refusal is True:
            verification_satisfied = verification_satisfied or bool(verification.get("refused"))
        if not verification_satisfied:
            failures.append(f"verification_failed:{verification.get('failure_reason') or 'unknown'}")

    evidence_count = len(state.get("evidence_items") or [])
    min_evidence = int(case.get("min_evidence_items") or 0)
    if evidence_count < min_evidence:
        failures.append(f"insufficient_evidence:{evidence_count}<{min_evidence}")

    refused = bool(verification.get("refused") or status in {"abstained", "clarification_required"})
    if isinstance(expected_refusal, bool) and refused != expected_refusal:
        failures.append(f"unexpected_refusal:{refused}")
    return not failures, failures


def _case_row(case: dict[str, Any], state: dict[str, Any], *, latency_ms: float, error: str | None) -> dict[str, Any]:
    trace = state.get("trace") or {}
    verification = state.get("verification") or {}
    step_results = trace.get("step_results") or state.get("step_results") or {}
    tool_errors = sum(1 for item in step_results.values() if item.get("status") in {"failed", "cancelled"})
    passed, expectation_failures = _evaluate_case(case, state, error)
    status = str(state.get("status") or "failed") if error is None else "failed"
    return {
        "id": case["id"],
        "task_family": str(case.get("task_family") or "unspecified"),
        "tags": list(case.get("tags") or []),
        "status": status,
        "benchmark_passed": passed,
        "expectation_failures": expectation_failures,
        "latency_ms": round(latency_ms, 3),
        "tool_error": bool(tool_errors or error),
        "verification_passed": bool(verification.get("passed")),
        "refused": bool(verification.get("refused") or status in {"abstained", "clarification_required"}),
        "evidence_count": len(state.get("evidence_items") or []),
        "claim_coverage": float(verification.get("claim_coverage", 0.0)),
        "unsupported_claim_rate": float(verification.get("unsupported_claim_rate", 0.0)),
        "reflection_count": int(state.get("reflection_count") or 0),
        "failure_reason": verification.get("failure_reason"),
        "error": error,
    }


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = [float(row["latency_ms"]) for row in rows]
    total = len(rows)
    families: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        families[row["task_family"]].append(row)

    failure_modes: Counter[str] = Counter()
    for row in rows:
        for failure in row["expectation_failures"]:
            failure_modes[failure] += 1
        if row.get("error"):
            failure_modes["runner_error"] += 1
        elif row.get("failure_reason"):
            failure_modes[str(row["failure_reason"])] += 1

    def rate(predicate) -> float:
        return round(sum(1 for row in rows if predicate(row)) / total, 6) if total else 0.0

    return {
        "total": total,
        "benchmark_pass_rate": rate(lambda row: row["benchmark_passed"]),
        "success_rate": rate(lambda row: row["status"] == "succeeded"),
        "abstention_rate": rate(lambda row: row["refused"]),
        "tool_error_rate": rate(lambda row: row["tool_error"]),
        "verification_pass_rate": rate(lambda row: row["verification_passed"]),
        "mean_latency_ms": round(statistics.mean(latencies), 3) if latencies else 0.0,
        "p95_latency_ms": round(_percentile_95(latencies), 3),
        "mean_claim_coverage": round(statistics.mean(row["claim_coverage"] for row in rows), 6) if rows else 0.0,
        "mean_unsupported_claim_rate": round(statistics.mean(row["unsupported_claim_rate"] for row in rows), 6) if rows else 0.0,
        "by_task_family": {
            family: {
                "total": len(items),
                "benchmark_pass_rate": round(sum(item["benchmark_passed"] for item in items) / len(items), 6),
                "success_rate": round(sum(item["status"] == "succeeded" for item in items) / len(items), 6),
                "abstention_rate": round(sum(item["refused"] for item in items) / len(items), 6),
                "tool_error_rate": round(sum(item["tool_error"] for item in items) / len(items), 6),
                "p95_latency_ms": round(_percentile_95([float(item["latency_ms"]) for item in items]), 3),
            }
            for family, items in sorted(families.items())
        },
        "failure_modes": dict(failure_modes.most_common()),
    }


def render_markdown(payload: dict[str, Any]) -> str:
    summary = payload["summary"]
    lines = [
        "# FBBP Agent End-to-End Benchmark",
        "",
        f"- Benchmark version: `{payload['benchmark_version']}`",
        f"- Adapter mode: `{payload['adapter_mode']}`",
        f"- Case manifest: `{payload['case_manifest']}`",
        "",
        "## Summary",
        "",
        "| Cases | Pass rate | Success rate | Abstention | Tool errors | P95 latency | Claim coverage | Unsupported claims |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
        f"| {summary['total']} | {summary['benchmark_pass_rate']:.2%} | {summary['success_rate']:.2%} | {summary['abstention_rate']:.2%} | {summary['tool_error_rate']:.2%} | {summary['p95_latency_ms']:.3f} ms | {summary['mean_claim_coverage']:.2%} | {summary['mean_unsupported_claim_rate']:.2%} |",
        "",
        "## Task Families",
        "",
        "| Task family | Cases | Pass rate | Success rate | Abstention | Tool errors | P95 latency |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for family, values in summary["by_task_family"].items():
        lines.append(f"| {family} | {values['total']} | {values['benchmark_pass_rate']:.2%} | {values['success_rate']:.2%} | {values['abstention_rate']:.2%} | {values['tool_error_rate']:.2%} | {values['p95_latency_ms']:.3f} ms |")
    lines.extend(["", "## Failure Modes", ""])
    if summary["failure_modes"]:
        lines.extend(f"- `{reason}`: {count}" for reason, count in summary["failure_modes"].items())
    else:
        lines.append("- None")
    return "\n".join(lines) + "\n"


def run_benchmark(cases: list[dict[str, Any]], *, adapter_mode: str, allow_local_fallback: bool = False, queue_root: Path | None = None) -> dict[str, Any]:
    registry = default_agent_registry() if adapter_mode == "fixture" else production_agent_registry(allow_local_fallback=allow_local_fallback)
    # Streamable HTTP MCP and public scientific clients share a process-level
    # connection/cache boundary. Production benchmark cases run sequentially so
    # transport contention is measured as a tool failure instead of being
    # introduced by the harness itself; fixture mode retains DAG concurrency.
    config = OrchestratorConfig(max_concurrency=1, reflection_budget=2) if adapter_mode == "real" else None
    engine = Orchestrator(registry, config=config, queue_root=queue_root)
    rows: list[dict[str, Any]] = []
    for case in cases:
        started = time.perf_counter()
        state: dict[str, Any] = {}
        error: str | None = None
        try:
            state = run_research_graph(case, orchestrator=engine)
        except Exception as exc:  # pragma: no cover - external integration boundary
            error = f"{type(exc).__name__}: {exc}"
        rows.append(_case_row(case, state, latency_ms=(time.perf_counter() - started) * 1000, error=error))
    return {"benchmark_version": BENCHMARK_VERSION, "adapter_mode": adapter_mode, "allow_local_fallback": allow_local_fallback, "cases": rows, "summary": _aggregate(rows)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a multi-case MCP/RAG/Agent benchmark with verifiable case expectations.")
    parser.add_argument("--cases", type=Path, required=True, help="JSONL ResearchCase benchmark manifest")
    parser.add_argument("--adapter-mode", choices=("fixture", "real"), required=True)
    parser.add_argument("--allow-local-fallback", action="store_true", help="Allow real adapters to fall back to fixture handlers; recorded in output.")
    parser.add_argument("--queue-root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--markdown-output", type=Path)
    args = parser.parse_args()
    payload = run_benchmark(_load_cases(args.cases), adapter_mode=args.adapter_mode, allow_local_fallback=args.allow_local_fallback, queue_root=args.queue_root)
    payload["case_manifest"] = str(args.cases)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.markdown_output:
        args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_output.write_text(render_markdown(payload), encoding="utf-8")
    print(json.dumps(payload["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
