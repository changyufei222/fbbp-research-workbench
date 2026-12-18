from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object at {path}")
    return payload


def build_replay_manifest(run_dir: Path, *, policy_version: str, retrieval_strategy: str | None = None) -> dict[str, Any]:
    request = _load_json(run_dir / "run_request.json")
    trace_path = run_dir / "execution_trace.json"
    trace = _load_json(trace_path) if trace_path.exists() else _load_json(run_dir / "run_record.json")
    return {
        "source_run_dir": str(run_dir.resolve()),
        "task_id": trace.get("task_id") or trace.get("run_id"),
        "trace_id": trace.get("trace_id"),
        "request": request,
        "policy_version": policy_version,
        "retrieval_strategy": retrieval_strategy,
        "replay_dimensions": ["route", "tool_execution", "evidence_items", "claims", "status"],
        "source_trace_file": str(trace_path if trace_path.exists() else run_dir / "run_record.json"),
    }


def compare_execution_traces(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    baseline_evidence = baseline.get("evidence_items") if isinstance(baseline.get("evidence_items"), list) else []
    candidate_evidence = candidate.get("evidence_items") if isinstance(candidate.get("evidence_items"), list) else []
    baseline_claims = baseline.get("claims") if isinstance(baseline.get("claims"), list) else []
    candidate_claims = candidate.get("claims") if isinstance(candidate.get("claims"), list) else []
    return {
        "baseline_status": baseline.get("status"),
        "candidate_status": candidate.get("status"),
        "status_changed": baseline.get("status") != candidate.get("status"),
        "route_changed": baseline.get("primary_route") != candidate.get("primary_route"),
        "evidence_count_delta": len(candidate_evidence) - len(baseline_evidence),
        "claim_count_delta": len(candidate_claims) - len(baseline_claims),
        "baseline_task_id": baseline.get("task_id"),
        "candidate_task_id": candidate.get("task_id"),
    }


def _trace_metrics(trace: dict[str, Any]) -> dict[str, Any]:
    evidence = trace.get("evidence_items") if isinstance(trace.get("evidence_items"), list) else []
    claims = trace.get("claims") if isinstance(trace.get("claims"), list) else []
    verification = trace.get("verification") if isinstance(trace.get("verification"), dict) else {}
    latency = trace.get("latency_ms")
    if latency is None and isinstance(trace.get("metadata"), dict):
        latency = trace["metadata"].get("latency_ms")
    return {
        "status": trace.get("status"),
        "route": trace.get("primary_route") or trace.get("route"),
        "evidence_count": len(evidence),
        "claim_count": len(claims),
        "claim_coverage": verification.get("claim_coverage"),
        "unsupported_claim_rate": verification.get("unsupported_claim_rate"),
        "latency_ms": latency,
    }


def _load_source_trace(manifest: dict[str, Any]) -> dict[str, Any]:
    source = manifest.get("source_trace_file")
    if not source:
        return {}
    path = Path(str(source))
    if not path.exists():
        return {}
    try:
        payload = _load_json(path)
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return payload


def replay_case(manifest: dict[str, Any], *, runner: Any | None = None, baseline_trace: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute the exact recorded request under a new policy/strategy.

    The runner is injectable for deterministic tests. The default uses the local
    LangGraph Control Plane and keeps the replay bounded to one case.
    """
    request = manifest.get("request") or {}
    case = request.get("case") if isinstance(request.get("case"), dict) else request
    if not isinstance(case, dict):
        raise ValueError("replay manifest request must contain a case object")
    replay_case_payload = dict(case)
    replay_case_payload["policy_version"] = manifest.get("policy_version")
    if manifest.get("retrieval_strategy"):
        replay_case_payload["retrieval_strategy"] = manifest["retrieval_strategy"]
    if runner is None:
        from control_plane.langgraph_workflow import run_research_graph

        runner = run_research_graph
    state = runner(replay_case_payload)
    trace = state.get("trace") if isinstance(state, dict) else None
    if not isinstance(trace, dict):
        trace = dict(state) if isinstance(state, dict) else {"status": "failed", "error": "runner_returned_no_trace"}
    baseline = baseline_trace if baseline_trace is not None else _load_source_trace(manifest)
    return {
        "manifest": manifest,
        "case": replay_case_payload,
        "candidate_trace": trace,
        "metrics": _trace_metrics(trace),
        "comparison": compare_execution_traces(baseline, trace),
    }


def replay_matrix(
    manifest: dict[str, Any],
    *,
    strategies: Iterable[str] | None = None,
    policy_versions: Iterable[str] | None = None,
    runner: Any | None = None,
) -> dict[str, Any]:
    """Replay one recorded case across policy/retrieval dimensions.

    Every row carries the exact derived manifest, candidate trace, metrics and
    comparison against the captured baseline, making the result suitable for
    regression reports and CI artifacts.
    """
    strategy_values = [str(value).strip() for value in (strategies or [manifest.get("retrieval_strategy") or "default"]) if str(value).strip()]
    policy_values = [str(value).strip() for value in (policy_versions or [manifest.get("policy_version") or "control_plane.v1"]) if str(value).strip()]
    baseline = _load_source_trace(manifest)
    rows: list[dict[str, Any]] = []
    for policy in policy_values:
        for strategy in strategy_values:
            derived = {**manifest, "policy_version": policy, "retrieval_strategy": strategy}
            result = replay_case(derived, runner=runner, baseline_trace=baseline)
            rows.append(
                {
                    "row_id": f"{policy}::{strategy}",
                    "policy_version": policy,
                    "retrieval_strategy": strategy,
                    "metrics": result["metrics"],
                    "comparison": result["comparison"],
                    "candidate_trace": result["candidate_trace"],
                }
            )
    succeeded = sum(row["metrics"].get("status") == "succeeded" for row in rows)
    return {
        "harness": "fbbp.agent-replay-harness.v1",
        "baseline": {"source_trace_file": manifest.get("source_trace_file"), "metrics": _trace_metrics(baseline)},
        "dimensions": {"policy_versions": policy_values, "retrieval_strategies": strategy_values},
        "rows": rows,
        "summary": {
            "row_count": len(rows),
            "succeeded_rows": succeeded,
            "success_rate": round(succeeded / len(rows), 6) if rows else 0.0,
            "status_counts": {status: sum(row["metrics"].get("status") == status for row in rows) for status in {row["metrics"].get("status") for row in rows}},
        },
    }


def render_replay_matrix_report(matrix: dict[str, Any]) -> str:
    """Render a compact, deterministic Markdown report for a replay matrix."""
    lines = [
        "# Agent Replay Matrix",
        "",
        f"- Harness: `{matrix.get('harness')}`",
        f"- Rows: `{matrix.get('summary', {}).get('row_count', 0)}`",
        f"- Success rate: `{matrix.get('summary', {}).get('success_rate', 0.0)}`",
        "",
        "| Policy | Retrieval strategy | Status | Evidence | Claims | Coverage | Unsupported rate | Latency ms |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in matrix.get("rows") or []:
        metrics = row.get("metrics") or {}
        lines.append(
            "| {policy} | {strategy} | {status} | {evidence} | {claims} | {coverage} | {unsupported} | {latency} |".format(
                policy=row.get("policy_version", ""),
                strategy=row.get("retrieval_strategy", ""),
                status=metrics.get("status", ""),
                evidence=metrics.get("evidence_count", 0),
                claims=metrics.get("claim_count", 0),
                coverage=metrics.get("claim_coverage", ""),
                unsupported=metrics.get("unsupported_claim_rate", ""),
                latency=metrics.get("latency_ms", ""),
            )
        )
    return "\n".join(lines) + "\n"
