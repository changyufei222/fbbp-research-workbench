from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from control_plane.a2a import build_child_envelope
from control_plane.agent_registry import AgentContext, AgentRegistry, default_agent_registry
from control_plane.planner import build_plan, validate_plan
from control_plane.worker_queue import claim_task, complete_task, create_task, fail_task


@dataclass
class OrchestratorConfig:
    max_steps: int = 6
    max_depth: int = 2
    max_concurrency: int = 2
    default_timeout_seconds: float = 30.0
    reflection_budget: int = 2


class Orchestrator:
    """Bounded dependency scheduler backed by A2A task envelopes."""

    def __init__(self, registry: AgentRegistry | None = None, *, config: OrchestratorConfig | None = None, queue_root: Path | None = None) -> None:
        self.registry = registry or default_agent_registry()
        self.config = config or OrchestratorConfig()
        self.queue_root = queue_root

    def plan(self, case: dict[str, Any], *, task_id: str) -> list[dict[str, Any]]:
        route = str(case.get("route") or "private_rag")
        return build_plan(route=route, query=str(case.get("query") or ""), task_id=task_id, registry=self.registry)

    def _execute_step(self, step: dict[str, Any], context: AgentContext, run_record: dict[str, Any], envelopes: list[dict[str, Any]], cancel_event: threading.Event) -> dict[str, Any]:
        spec = self.registry.validate_tool(str(step["agent"]), str(step["tool"]))
        timeout = float(step.get("timeout_seconds") or spec.timeout_seconds or self.config.default_timeout_seconds)
        max_retries = int(step.get("max_retries", spec.max_retries))
        last_error: dict[str, Any] | None = None
        for attempt in range(max_retries + 1):
            if cancel_event.is_set():
                return {"status": "cancelled", "error": {"code": "cancelled", "retryable": False}}
            child_id = f"{step['id']}_attempt_{attempt + 1}_{uuid4().hex[:8]}"
            child = {"child_run_id": child_id, "route": str(step["tool"]), "status": "running", "artifact_dir": None}
            hop_index = len(envelopes) // 2 + 1
            request_envelope = build_child_envelope(run_record=run_record, child_run=child, hop_index=hop_index, message_type="child_run_request")
            envelopes.append(request_envelope)
            queue_root = self.queue_root or Path("runs/control_plane/a2a_queue")
            queue_config = {"queue_backend": "file", "queue_root": str(queue_root), "dead_letter_root": str(queue_root / "dead_letters"), "max_attempts": 1, "backoff_seconds": 0, "lease_seconds": max(60, int(timeout) + 5), "push_notifications": {"enabled": False}}
            task = create_task(envelope=request_envelope, input_payload={"query": context.query, "metadata": {"agent": step["agent"], "tool": step["tool"], "attempt": attempt + 1}}, queue_root=self.queue_root, config=queue_config)
            claimed = claim_task(task["task_id"], queue_root=self.queue_root, worker_id=f"orchestrator:{step['agent']}", config=queue_config)
            if not claimed:
                last_error = {"code": "queue_claim_failed", "retryable": True}
                continue
            started = time.perf_counter()
            try:
                pool = ThreadPoolExecutor(max_workers=1)
                future = pool.submit(self.registry.invoke, step["agent"], step["tool"], context, step)
                try:
                    result = future.result(timeout=timeout)
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
                result = {**result, "status": "succeeded", "latency_ms": round((time.perf_counter() - started) * 1000, 3), "attempt": attempt + 1}
                child_result = {**child, "status": "succeeded"}
                result_envelope = build_child_envelope(run_record=run_record, child_run=child_result, hop_index=hop_index, message_type="child_run_result")
                envelopes.append(result_envelope)
                complete_task(task["task_id"], result_envelope=result_envelope, artifacts=[{"artifactId": child_id, "parts": [{"text": "step completed"}]}], queue_root=self.queue_root, config=queue_config)
                return result
            except FutureTimeoutError:
                last_error = {"code": "step_timeout", "message": f"step exceeded {timeout}s", "retryable": True, "attempt": attempt + 1}
            except Exception as exc:  # pragma: no cover - exercised by integration tests
                last_error = {"code": "step_error", "message": str(exc), "retryable": True, "attempt": attempt + 1}
            child_error = {**child, "status": "failed", "error": last_error}
            envelopes.append(build_child_envelope(run_record=run_record, child_run=child_error, hop_index=hop_index, message_type="child_run_error"))
            fail_task(task["task_id"], error=last_error, queue_root=self.queue_root, config=queue_config)
        return {"status": "failed", "error": last_error or {"code": "step_failed", "retryable": False}, "attempt": max_retries + 1}

    def execute_plan(self, case: dict[str, Any], plan: list[dict[str, Any]], *, task_id: str, trace_id: str, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        validate_plan(plan, self.registry, max_steps=self.config.max_steps, max_depth=self.config.max_depth)
        cancel_event = cancel_event or threading.Event()
        run_record = {"run_id": task_id, "trace_id": trace_id, "primary_route": case.get("route"), "requested_mode": case.get("requested_mode"), "executor": {"name": "fbbp_orchestrator", "mode": "bounded_dag"}, "request_summary": {"query_preview": case.get("query")}}
        envelopes: list[dict[str, Any]] = []
        results: dict[str, dict[str, Any]] = {}
        remaining = {str(step["id"]): step for step in plan}
        by_id = {str(step["id"]): step for step in plan}
        with ThreadPoolExecutor(max_workers=self.config.max_concurrency) as pool:
            while remaining:
                if cancel_event.is_set():
                    for step in remaining.values():
                        step["status"] = "cancelled"
                    return {"status": "cancelled", "plan": plan, "step_results": results, "a2a_envelopes": envelopes}
                ready = [
                    step
                    for step in remaining.values()
                    if all(
                        str(dep) in results
                        and (
                            results[str(dep)].get("status") == "succeeded"
                            or not by_id[str(dep)].get("required", True)
                        )
                        for dep in step.get("depends_on") or []
                    )
                ]
                blocked = [
                    step
                    for step in remaining.values()
                    if any(
                        str(dep) in results
                        and results[str(dep)].get("status") in {"failed", "cancelled"}
                        and by_id[str(dep)].get("required", True)
                        for dep in step.get("depends_on") or []
                    )
                ]
                if blocked:
                    for step in blocked:
                        step["status"] = "cancelled"
                        results[str(step["id"])] = {"status": "cancelled", "error": {"code": "dependency_failed", "retryable": False}}
                        remaining.pop(str(step["id"]), None)
                    continue
                if not ready:
                    raise RuntimeError("planner produced an unschedulable DAG")
                futures = {}
                for step in ready[: self.config.max_concurrency]:
                    context = AgentContext(task_id=task_id, trace_id=trace_id, query=str(case.get("query") or ""), case=case, completed_results=dict(results))
                    futures[str(step["id"])] = (step, pool.submit(self._execute_step, step, context, run_record, envelopes, cancel_event))
                for step_id, (step, future) in futures.items():
                    result = future.result()
                    results[step_id] = result
                    step["status"] = result.get("status", "failed")
                    step["retry_count"] = max(0, int(result.get("attempt", 1)) - 1)
                    remaining.pop(step_id, None)
        required_failed = any(step.get("required") and results.get(str(step["id"]), {}).get("status") != "succeeded" for step in plan)
        optional_failed = any(not step.get("required") and results.get(str(step["id"]), {}).get("status") != "succeeded" for step in plan)
        status = "failed" if required_failed else ("partial" if optional_failed else "succeeded")
        evidence = []
        claims = []
        for result in results.values():
            evidence.extend(result.get("evidence_items") or [])
            claims.extend(result.get("claims") or [])
        evidence = self._dedupe_items(evidence)
        claims = self._dedupe_items(claims)
        return {"status": status, "task_id": task_id, "trace_id": trace_id, "plan": plan, "step_results": results, "evidence_items": evidence, "claims": claims, "a2a_envelopes": envelopes}

    @staticmethod
    def _dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        output: list[dict[str, Any]] = []
        for item in items:
            key = str(item.get("id") or item.get("claim_id") or "")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            output.append(item)
        return output

    def verify(self, trace: dict[str, Any]) -> dict[str, Any]:
        evidence = trace.get("evidence_items") or []
        claims = trace.get("claims") or []
        policy = trace.get("verification_policy") or {}
        min_coverage = float(policy.get("min_claim_coverage", 1.0))
        max_unsupported_rate = float(policy.get("max_unsupported_claim_rate", 0.0))
        min_confidence = float(policy.get("min_confidence", 0.0))
        min_evidence_score = float(policy.get("min_evidence_score", 0.0))
        evidence_ids = {str(item.get("id")) for item in evidence if item.get("id") is not None}
        supported: list[dict[str, Any]] = []
        unresolved: list[dict[str, Any]] = []
        low_confidence: list[dict[str, Any]] = []
        claim_results: list[dict[str, Any]] = []
        for index, claim in enumerate(claims):
            refs = {str(ref) for ref in claim.get("evidence_refs") or claim.get("citation_refs") or []}
            matched_refs = sorted(refs.intersection(evidence_ids))
            raw_confidence = claim.get("confidence", claim.get("support_score", 1.0))
            try:
                confidence = float(raw_confidence)
            except (TypeError, ValueError):
                confidence = 0.0
            item = {**claim, "claim_index": index, "matched_evidence_refs": matched_refs, "supported": bool(matched_refs), "confidence": confidence}
            claim_results.append(item)
            if matched_refs:
                supported.append(item)
            else:
                unresolved.append(item)
            if confidence < min_confidence:
                low_confidence.append(item)
        claim_count = len(claims)
        supported_count = len(supported)
        claim_coverage = supported_count / claim_count if claim_count else (1.0 if evidence else 0.0)
        unsupported_rate = len(unresolved) / claim_count if claim_count else 0.0
        confidence_values = [item["confidence"] for item in claim_results]
        min_observed_confidence = min(confidence_values) if confidence_values else 1.0
        evidence_scores: list[float] = []
        for item in evidence:
            try:
                score = float(item.get("score"))
            except (TypeError, ValueError):
                continue
            if score == score:
                evidence_scores.append(score)
        max_evidence_score = max(evidence_scores, default=0.0)
        evidence_score_ok = bool(evidence) and (min_evidence_score <= 0.0 or max_evidence_score >= min_evidence_score)
        checks = {
            "evidence_present": bool(evidence),
            "evidence_score_threshold": evidence_score_ok,
            "claim_coverage": claim_coverage >= min_coverage,
            "unsupported_claim_rate": unsupported_rate <= max_unsupported_rate,
            "confidence_threshold": not low_confidence,
        }
        passed = all(checks.values())
        if not evidence:
            failure_reason = "no_evidence"
        elif not evidence_score_ok:
            failure_reason = "low_evidence_score"
        elif low_confidence:
            failure_reason = "low_confidence_claim"
        elif unresolved:
            failure_reason = "unsupported_claim"
        elif claim_coverage < min_coverage:
            failure_reason = "claim_coverage_below_threshold"
        else:
            failure_reason = None
        return {
            "passed": passed,
            "refused": not passed,
            "evidence_count": len(evidence),
            "claim_count": claim_count,
            "supported_claim_count": supported_count,
            "claim_coverage": round(claim_coverage, 6),
            "unsupported_claim_rate": round(unsupported_rate, 6),
            "min_observed_confidence": round(min_observed_confidence, 6),
            "max_evidence_score": round(max_evidence_score, 6),
            "unsupported_claims": unresolved,
            "low_confidence_claims": low_confidence,
            "claim_results": claim_results,
            "checks": checks,
            "policy": {"min_claim_coverage": min_coverage, "max_unsupported_claim_rate": max_unsupported_rate, "min_confidence": min_confidence, "min_evidence_score": min_evidence_score},
            "failure_reason": failure_reason,
            "refusal_reason": failure_reason if not passed else None,
        }
