from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


class AgentRegistryError(RuntimeError):
    pass


class ToolPermissionError(AgentRegistryError):
    pass


@dataclass
class AgentContext:
    task_id: str
    trace_id: str
    query: str
    case: dict[str, Any]
    completed_results: dict[str, dict[str, Any]] = field(default_factory=dict)


AgentHandler = Callable[[AgentContext, dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class AgentSpec:
    name: str
    allowed_tools: frozenset[str]
    handler: AgentHandler
    timeout_seconds: float = 30.0
    max_retries: int = 1


class AgentRegistry:
    """Explicit agent and tool ownership registry used by the orchestrator."""

    def __init__(self, specs: list[AgentSpec] | None = None) -> None:
        self._agents: dict[str, AgentSpec] = {}
        for spec in specs or []:
            self.register(spec)

    def register(self, spec: AgentSpec) -> None:
        if not spec.name.strip():
            raise AgentRegistryError("agent name is required")
        if not spec.allowed_tools:
            raise AgentRegistryError(f"agent {spec.name} must own at least one tool")
        if spec.timeout_seconds <= 0:
            raise AgentRegistryError("agent timeout must be positive")
        if spec.max_retries < 0:
            raise AgentRegistryError("agent max_retries cannot be negative")
        if spec.name in self._agents:
            raise AgentRegistryError(f"duplicate agent: {spec.name}")
        self._agents[spec.name] = spec

    def get(self, name: str) -> AgentSpec:
        try:
            return self._agents[name]
        except KeyError as exc:
            raise AgentRegistryError(f"unknown agent: {name}") from exc

    def validate_tool(self, agent: str, tool: str) -> AgentSpec:
        spec = self.get(agent)
        if tool not in spec.allowed_tools:
            raise ToolPermissionError(f"agent {agent} is not allowed to call {tool}")
        return spec

    def invoke(self, agent: str, tool: str, context: AgentContext, step: dict[str, Any]) -> dict[str, Any]:
        spec = self.validate_tool(agent, tool)
        result = spec.handler(context, step)
        if not isinstance(result, dict):
            raise AgentRegistryError(f"agent {agent} returned a non-object result")
        return result

    def names(self) -> list[str]:
        return sorted(self._agents)


def default_agent_registry() -> AgentRegistry:
    """Build deterministic local agents; production adapters can replace handlers."""

    def evidence_handler(context: AgentContext, step: dict[str, Any]) -> dict[str, Any]:
        key = "public_evidence" if step["agent"] == "public_validation_agent" else "evidence_items"
        return {"evidence_items": list(context.case.get(key) or [])}

    def compiler_handler(context: AgentContext, _step: dict[str, Any]) -> dict[str, Any]:
        return {"compiler_result": context.case.get("compiler_result") or {"status": "clarification_required"}}

    def verifier_handler(context: AgentContext, _step: dict[str, Any]) -> dict[str, Any]:
        evidence = []
        for result in context.completed_results.values():
            evidence.extend(result.get("evidence_items") or [])
        return {"passed": bool(evidence), "evidence_items": evidence, "failure_reason": None if evidence else "no_evidence"}

    def report_handler(context: AgentContext, _step: dict[str, Any]) -> dict[str, Any]:
        evidence = []
        for result in context.completed_results.values():
            evidence.extend(result.get("evidence_items") or [])
        unique_evidence = []
        seen_ids: set[str] = set()
        for item in evidence:
            item_id = str(item.get("id") or "")
            if item_id and item_id in seen_ids:
                continue
            if item_id:
                seen_ids.add(item_id)
            unique_evidence.append(item)
        return {"report": {"query": context.query, "evidence_count": len(unique_evidence), "status": "grounded" if unique_evidence else "abstained"}}

    return AgentRegistry(
        [
            AgentSpec("retrieval_agent", frozenset({"private_rag"}), evidence_handler),
            AgentSpec("public_validation_agent", frozenset({"public_science_lookup"}), evidence_handler),
            AgentSpec("query_compiler_agent", frozenset({"query_compiler"}), compiler_handler),
            AgentSpec("evidence_verifier", frozenset({"evidence_gate", "claim_verifier"}), verifier_handler),
            AgentSpec("report_agent", frozenset({"report_assembler"}), report_handler),
        ]
    )
