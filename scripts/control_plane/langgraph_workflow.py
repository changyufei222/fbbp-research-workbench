from __future__ import annotations

import re
import threading
from typing import Any, TypedDict
from uuid import uuid4

from langgraph.graph import END, StateGraph

from control_plane.orchestrator import Orchestrator


class ResearchGraphState(TypedDict, total=False):
    case: dict[str, Any]
    task_id: str
    trace_id: str
    route: str
    rewritten_queries: list[str]
    plan: list[dict[str, Any]]
    step_results: dict[str, dict[str, Any]]
    evidence_items: list[dict[str, Any]]
    claims: list[dict[str, Any]]
    verification: dict[str, Any]
    reflection_events: list[dict[str, Any]]
    reflection_count: int
    reflection_actions: list[dict[str, Any]]
    trace: dict[str, Any]
    report: dict[str, Any]
    status: str


def build_research_graph(orchestrator: Orchestrator):
    graph = StateGraph(ResearchGraphState)

    def classify(state: ResearchGraphState) -> dict[str, Any]:
        query = str(state.get("case", {}).get("query") or "")
        lowered = query.casefold()
        route = "query_compiler" if "candidate_search" in lowered or "dsl" in lowered else ("public_lookup" if any(term in lowered for term in ("pubmed", "uniprot", "pdb")) else "private_rag")
        case = {**state.get("case", {}), "route": route}
        return {"route": route, "case": case}

    def rewrite(state: ResearchGraphState) -> dict[str, Any]:
        query = re.sub(r"\s+", " ", str(state["case"].get("query") or "")).strip()
        identifiers = re.findall(r"\b(?:INT|PROT|TBP)-\d+\b", query, flags=re.IGNORECASE)
        normalized_entities = list(dict.fromkeys(item.upper() for item in identifiers))
        without_entities = query
        for entity in normalized_entities:
            without_entities = re.sub(re.escape(entity), "", without_entities, flags=re.IGNORECASE)
        canonical = f"{' '.join(normalized_entities)} {re.sub(r'\\s+', ' ', without_entities).strip()}".strip()
        rewritten = list(dict.fromkeys([canonical, query]))
        case = {**state.get("case", {}), "retrieval_query": canonical, "retrieval_queries": rewritten}
        return {"rewritten_queries": rewritten, "case": case}

    def plan(state: ResearchGraphState) -> dict[str, Any]:
        task_id = state.get("task_id") or f"task_{uuid4().hex}"
        trace_id = state.get("trace_id") or f"trace_{uuid4().hex}"
        return {"task_id": task_id, "trace_id": trace_id, "plan": orchestrator.plan(state["case"], task_id=task_id)}

    def execute(state: ResearchGraphState) -> dict[str, Any]:
        trace = orchestrator.execute_plan(state["case"], state["plan"], task_id=state["task_id"], trace_id=state["trace_id"], cancel_event=threading.Event())
        if state["case"].get("verification_policy"):
            trace["verification_policy"] = state["case"]["verification_policy"]
        return {"trace": trace, "status": trace["status"], "step_results": trace["step_results"], "evidence_items": trace["evidence_items"], "claims": trace["claims"]}

    def verify(state: ResearchGraphState) -> dict[str, Any]:
        verification = orchestrator.verify(state.get("trace") or {})
        return {"verification": verification}

    def reflection(state: ResearchGraphState) -> dict[str, Any]:
        count = int(state.get("reflection_count") or 0) + 1
        verification = state.get("verification") or {}
        reason = str(verification.get("failure_reason") or "unknown")
        if reason in {"no_evidence", "low_evidence_score"} or verification.get("claim_coverage", 1.0) < 1.0:
            action = "expand_retrieval"
        elif reason == "low_confidence_claim":
            action = "switch_reranker"
        elif reason == "unsupported_claim":
            action = "clarify"
        elif reason in {"tool_error", "step_timeout"}:
            action = "switch_transport"
        else:
            action = "retry"
        event = {"reflection_reason": reason, "failed_checks": verification.get("unsupported_claims", []) + verification.get("low_confidence_claims", []), "selected_action": action, "retry_count": count, "final_resolution": "retry" if count < orchestrator.config.reflection_budget else "abstain"}
        case = dict(state["case"])
        case["reflection_count"] = count
        case["reflection_action"] = action
        if action == "expand_retrieval":
            case["top_k"] = min(int(case.get("top_k") or 5) * 2, 50)
            case["retrieval_strategy"] = "rrf"
        elif action == "switch_reranker":
            case["reranker_enabled"] = True
        elif action == "switch_transport":
            case["mcp_transport"] = "http" if case.get("mcp_transport") == "stdio" else "stdio"
        elif action == "clarify":
            case["clarification_required"] = True
        return {"reflection_count": count, "reflection_actions": [*(state.get("reflection_actions") or []), event], "reflection_events": [*(state.get("reflection_events") or []), event], "case": case}

    def report(state: ResearchGraphState) -> dict[str, Any]:
        verification = state.get("verification") or {}
        status = "succeeded" if verification.get("passed") else "abstained"
        report_payload = {"status": status, "query": state["case"].get("query"), "evidence_items": state.get("evidence_items", []), "claims": state.get("claims", []), "verification": verification}
        trace = {**(state.get("trace") or {}), "status": status, "reflection_events": state.get("reflection_events", []), "reflection_actions": state.get("reflection_actions", [])}
        return {"status": status, "report": report_payload, "trace": trace}

    graph.add_node("classify", classify)
    graph.add_node("rewrite", rewrite)
    graph.add_node("plan", plan)
    graph.add_node("execute", execute)
    graph.add_node("verify", verify)
    graph.add_node("reflection", reflection)
    graph.add_node("report", report)
    graph.set_entry_point("classify")
    graph.add_edge("classify", "rewrite")
    graph.add_edge("rewrite", "plan")
    graph.add_edge("plan", "execute")
    graph.add_edge("execute", "verify")
    graph.add_conditional_edges("verify", lambda state: "report" if (state.get("verification") or {}).get("passed") or int(state.get("reflection_count") or 0) >= orchestrator.config.reflection_budget else "reflection", {"reflection": "reflection", "report": "report"})
    graph.add_conditional_edges("reflection", lambda state: "execute" if int(state.get("reflection_count") or 0) < orchestrator.config.reflection_budget else "report", {"execute": "execute", "report": "report"})
    graph.add_edge("report", END)
    return graph.compile()


def run_research_graph(case: dict[str, Any], *, orchestrator: Orchestrator | None = None) -> ResearchGraphState:
    engine = orchestrator or Orchestrator()
    return build_research_graph(engine).invoke({"case": case, "task_id": case.get("task_id") or f"task_{uuid4().hex}", "trace_id": case.get("trace_id") or f"trace_{uuid4().hex}", "reflection_count": 0, "reflection_events": [], "reflection_actions": []})
