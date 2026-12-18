from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID


SCHEMA_VERSION = "fbbp.research.v1"
TERMINAL_STATUSES = {"succeeded", "failed", "clarification_required", "abstained", "cancelled", "partial"}
VALID_STATUSES = {"planned", "running", *TERMINAL_STATUSES}


class ContractValidationError(ValueError):
    """Raised when a cross-repository payload breaks the research contract."""


def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractValidationError(f"{name} must be an object")
    return value


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractValidationError(f"{name} must be a non-empty string")
    return value.strip()


def _require_uuid(value: Any, name: str) -> str:
    text = _require_text(value, name)
    try:
        UUID(text)
    except (ValueError, AttributeError) as exc:
        raise ContractValidationError(f"{name} must be a UUID") from exc
    return text


def _require_list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise ContractValidationError(f"{name} must be an array")
    return value


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_research_case(payload: dict[str, Any]) -> dict[str, Any]:
    case = _require_mapping(payload, "ResearchCase")
    _require_text(case.get("schema_version"), "ResearchCase.schema_version")
    _require_uuid(case.get("task_id"), "ResearchCase.task_id")
    _require_text(case.get("query"), "ResearchCase.query")
    _require_text(case.get("task_family"), "ResearchCase.task_family")
    _require_list(case.get("tags", []), "ResearchCase.tags")
    _require_list(case.get("expected_entities", []), "ResearchCase.expected_entities")
    _require_list(case.get("gold_evidence_ids", []), "ResearchCase.gold_evidence_ids")
    return case


def validate_evidence_item(payload: dict[str, Any]) -> dict[str, Any]:
    item = _require_mapping(payload, "EvidenceItem")
    _require_text(item.get("id"), "EvidenceItem.id")
    _require_text(item.get("source"), "EvidenceItem.source")
    _require_text(item.get("chunk_id"), "EvidenceItem.chunk_id")
    _require_text(item.get("retrieval_method"), "EvidenceItem.retrieval_method")
    _require_list(item.get("entity_ids", []), "EvidenceItem.entity_ids")
    if "content" in item and not isinstance(item["content"], str):
        raise ContractValidationError("EvidenceItem.content must be a string")
    return item


def validate_claim(payload: dict[str, Any], evidence_ids: set[str]) -> dict[str, Any]:
    claim = _require_mapping(payload, "Claim")
    _require_text(claim.get("id"), "Claim.id")
    _require_text(claim.get("text"), "Claim.text")
    support_status = _require_text(claim.get("support_status"), "Claim.support_status")
    if support_status not in {"supported", "uncertain", "unsupported"}:
        raise ContractValidationError("Claim.support_status is invalid")
    refs = _require_list(claim.get("evidence_refs", []), "Claim.evidence_refs")
    if support_status == "supported" and not refs:
        raise ContractValidationError("supported Claim requires evidence_refs")
    unresolved = [ref for ref in refs if ref not in evidence_ids]
    if unresolved:
        raise ContractValidationError(f"Claim has unresolved evidence_refs: {unresolved}")
    return claim


def validate_plan_step(payload: dict[str, Any]) -> dict[str, Any]:
    step = _require_mapping(payload, "PlanStep")
    _require_text(step.get("id"), "PlanStep.id")
    _require_text(step.get("agent"), "PlanStep.agent")
    _require_text(step.get("purpose"), "PlanStep.purpose")
    if not isinstance(step.get("required"), bool):
        raise ContractValidationError("PlanStep.required must be a boolean")
    _require_list(step.get("depends_on", []), "PlanStep.depends_on")
    status = _require_text(step.get("status"), "PlanStep.status")
    if status not in VALID_STATUSES:
        raise ContractValidationError("PlanStep.status is invalid")
    return step


def validate_execution_trace(payload: dict[str, Any]) -> dict[str, Any]:
    trace = _require_mapping(payload, "ExecutionTrace")
    if trace.get("schema_version") != SCHEMA_VERSION:
        raise ContractValidationError(f"ExecutionTrace.schema_version must be {SCHEMA_VERSION}")
    _require_uuid(trace.get("task_id"), "ExecutionTrace.task_id")
    _require_uuid(trace.get("trace_id"), "ExecutionTrace.trace_id")
    _require_text(trace.get("created_at_utc"), "ExecutionTrace.created_at_utc")
    status = _require_text(trace.get("status"), "ExecutionTrace.status")
    if status not in VALID_STATUSES:
        raise ContractValidationError("ExecutionTrace.status is invalid")
    steps = _require_list(trace.get("plan", []), "ExecutionTrace.plan")
    step_ids = set()
    for step in steps:
        validated = validate_plan_step(step)
        if validated["id"] in step_ids:
            raise ContractValidationError(f"duplicate PlanStep.id: {validated['id']}")
        step_ids.add(validated["id"])
    evidence = _require_list(trace.get("evidence_items", []), "ExecutionTrace.evidence_items")
    evidence_ids = set()
    for item in evidence:
        validated = validate_evidence_item(item)
        if validated["id"] in evidence_ids:
            raise ContractValidationError(f"duplicate EvidenceItem.id: {validated['id']}")
        evidence_ids.add(validated["id"])
    for claim in _require_list(trace.get("claims", []), "ExecutionTrace.claims"):
        validate_claim(claim, evidence_ids)
    return trace


def build_success_envelope(*, task_id: str, trace_id: str, result: dict[str, Any], diagnostics: dict[str, Any] | None = None) -> dict[str, Any]:
    _require_uuid(task_id, "task_id")
    _require_uuid(trace_id, "trace_id")
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "task_id": task_id,
        "trace_id": trace_id,
        "created_at_utc": _now_utc(),
        "status": "succeeded",
        "result": result,
        "diagnostics": diagnostics or {},
    }


def build_error_envelope(*, task_id: str, trace_id: str, code: str, message: str, retryable: bool, step_id: str | None = None, diagnostics: dict[str, Any] | None = None) -> dict[str, Any]:
    _require_uuid(task_id, "task_id")
    _require_uuid(trace_id, "trace_id")
    return {
        "ok": False,
        "schema_version": SCHEMA_VERSION,
        "task_id": task_id,
        "trace_id": trace_id,
        "created_at_utc": _now_utc(),
        "status": "failed",
        "error": {"code": _require_text(code, "code"), "message": _require_text(message, "message"), "retryable": bool(retryable), "step_id": step_id},
        "diagnostics": diagnostics or {},
    }
