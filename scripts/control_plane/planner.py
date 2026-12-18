from __future__ import annotations

from typing import Any

from control_plane.agent_registry import AgentRegistry


class PlanValidationError(ValueError):
    pass


def validate_plan(plan: list[dict[str, Any]], registry: AgentRegistry, *, max_steps: int = 6, max_depth: int = 2) -> list[dict[str, Any]]:
    if not plan or len(plan) > max_steps:
        raise PlanValidationError(f"plan must contain 1..{max_steps} steps")
    ids = {str(step.get("id") or "") for step in plan}
    if "" in ids or len(ids) != len(plan):
        raise PlanValidationError("plan step ids must be unique and non-empty")
    by_id = {str(step["id"]): step for step in plan}
    for step in plan:
        agent = str(step.get("agent") or "")
        tool = str(step.get("tool") or "")
        registry.validate_tool(agent, tool)
        deps = [str(item) for item in step.get("depends_on") or []]
        if any(dep not in by_id for dep in deps):
            raise PlanValidationError(f"step {step['id']} references an unknown dependency")
        step["depends_on"] = deps

    visiting: set[str] = set()
    visited: set[str] = set()

    def depth(step_id: str) -> int:
        if step_id in visiting:
            raise PlanValidationError("plan contains a dependency cycle")
        if step_id in visited:
            return 0
        visiting.add(step_id)
        value = max((depth(dep) for dep in by_id[step_id]["depends_on"]), default=0) + 1
        visiting.remove(step_id)
        visited.add(step_id)
        return value

    max_plan_depth = max(depth(step_id) for step_id in by_id)
    if max_plan_depth > max_depth + 1:
        raise PlanValidationError(f"plan depth {max_plan_depth} exceeds limit {max_depth + 1}")
    return plan


def build_plan(*, route: str, query: str, task_id: str, registry: AgentRegistry) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = [
        {"id": "s1_retrieval", "agent": "retrieval_agent", "tool": "private_rag", "depends_on": [], "required": True, "purpose": "retrieve private evidence"},
        {"id": "s2_public", "agent": "public_validation_agent", "tool": "public_science_lookup", "depends_on": [], "required": False, "purpose": "validate public evidence"},
        {"id": "s3_verify", "agent": "evidence_verifier", "tool": "evidence_gate", "depends_on": ["s1_retrieval", "s2_public"], "required": True, "purpose": "verify evidence coverage"},
        {"id": "s4_report", "agent": "report_agent", "tool": "report_assembler", "depends_on": ["s3_verify"], "required": True, "purpose": "render grounded report"},
    ]
    if route == "public_lookup":
        steps[0] = {**steps[0], "agent": "public_validation_agent", "tool": "public_science_lookup", "purpose": "retrieve public evidence"}
    if route == "query_compiler":
        steps[0] = {"id": "s1_compile", "agent": "query_compiler_agent", "tool": "query_compiler", "depends_on": [], "required": True, "purpose": "compile supported DSL"}
        steps[1] = {"id": "s2_report", "agent": "report_agent", "tool": "report_assembler", "depends_on": ["s1_compile"], "required": True, "purpose": "render compiler result"}
        steps = steps[:2]
    for step in steps:
        step.update({"status": "planned", "retry_count": 0, "idempotency_key": f"{task_id}:{step['id']}", "request": {"query": query}})
    return validate_plan(steps, registry)
