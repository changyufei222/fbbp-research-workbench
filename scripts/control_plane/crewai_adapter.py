from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

from crewai import Agent, Crew, Process, Task
from crewai.llms.base_llm import BaseLLM
from crewai.tools import BaseTool

from control_plane.agent_registry import AgentContext, AgentRegistry


_ACTIVE_TOOL_CALLS: list[dict[str, Any]] = []
_ACTIVE_CREW_RUNS: dict[str, dict[str, Any]] = {}


@dataclass(frozen=True)
class CrewExperimentResult:
    crew_output: str
    task_outputs: list[str]
    tool_calls: list[dict[str, Any]]
    llm_calls: list[dict[str, Any]]


class FBBPEvidenceTool(BaseTool):
    name: str = "fbbp_evidence_lookup"
    description: str = "Retrieve evidence rows for an FBBP query. Input is a query string."
    evidence_items: list[dict[str, Any]]
    calls: list[dict[str, Any]]

    def _run(self, query: str) -> str:
        query_terms = {item.casefold() for item in re.findall(r"[A-Za-z0-9_-]+", query)}
        matches = []
        for evidence in self.evidence_items:
            haystack = " ".join(str(evidence.get(key) or "") for key in ("id", "source", "content")).casefold()
            if not query_terms or any(term in haystack for term in query_terms):
                matches.append(evidence)
        selected = matches or self.evidence_items
        payload = [{"id": item.get("id"), "source": item.get("source"), "content": item.get("content")} for item in selected[:5]]
        call = {"tool": self.name, "query": query, "result_count": len(payload), "evidence_ids": [item["id"] for item in payload if item.get("id")]}
        self.calls.append(call)
        _ACTIVE_TOOL_CALLS.append(call)
        return json.dumps(payload, ensure_ascii=False)


class DeterministicFixtureLLM(BaseLLM):
    """Offline LLM used only to make CrewAI orchestration reproducible in CI/smoke."""

    model: str = "fbbp-deterministic-fixture"
    provider: str = "fixture"
    call_count: int = 0
    call_log: list[dict[str, Any]] = []
    action_name: str | None = None
    action_query: str = "FBBP evidence"
    final_text: str = "The task completed with a bounded result."

    def supports_function_calling(self) -> bool:
        """Route the fixture through CrewAI's text ReAct parser."""
        return False

    def call(self, messages: str | list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, **_: Any) -> str:
        self.call_count += 1
        prompt = messages if isinstance(messages, str) else "\n".join(str(item.get("content") or "") for item in messages)
        self.call_log.append({"call": self.call_count, "has_tools": bool(tools), "prompt_tail": prompt[-500:]})
        if self.call_count == 1 and self.action_name:
            payload = json.dumps({"query": self.action_query}, ensure_ascii=False)
            return f"Thought: I need the assigned tool result before writing a result.\nAction: {self.action_name}\nAction Input: {payload}"
        final_text = self.final_text
        if self.call_count >= 3 and "Evidence retrieved" in final_text:
            final_text = "Verified conclusion: the claim is accepted only when linked to the retrieved evidence items."
        return f"Final Answer: {final_text}"


def run_crewai_experiment(query: str, evidence_items: list[dict[str, Any]], *, external: bool = False) -> CrewExperimentResult:
    """Run a real sequential CrewAI crew over the local evidence-tool adapter."""
    _ACTIVE_TOOL_CALLS.clear()
    tool_calls: list[dict[str, Any]] = []
    tool = FBBPEvidenceTool(evidence_items=evidence_items, calls=tool_calls)
    llm = _build_crewai_llm(
        action_name="fbbp_evidence_lookup",
        action_query=query,
        final_text="Evidence retrieved from the FBBP fixture is sufficient for a bounded evidence summary.",
    ) if external else DeterministicFixtureLLM(
        model="fbbp-deterministic-fixture",
        provider="fixture",
        action_name="fbbp_evidence_lookup",
        action_query=query,
        final_text="Evidence retrieved from the FBBP fixture is sufficient for a bounded evidence summary.",
    )
    researcher = Agent(
        role="FBBP Evidence Researcher",
        goal="Retrieve traceable FBBP evidence for the requested research question.",
        backstory="You only use the assigned evidence tool and preserve source identifiers.",
        tools=[tool],
        llm=llm,
        allow_delegation=False,
        max_iter=3,
        verbose=False,
    )
    verifier = Agent(
        role="FBBP Claim Verifier",
        goal="Produce an evidence-bounded conclusion from the research task output.",
        backstory="You accept conclusions only when the research task supplies evidence.",
        llm=llm,
        allow_delegation=False,
        max_iter=2,
        verbose=False,
    )
    research_task = Task(
        description="Retrieve traceable evidence for this question: {query}. Use the FBBP evidence tool before answering.",
        expected_output="A concise evidence summary with source identifiers.",
        agent=researcher,
    )
    verify_task = Task(
        description="Review the preceding evidence summary and return a bounded conclusion without introducing unsupported claims.",
        expected_output="A verified conclusion constrained to the supplied evidence.",
        agent=verifier,
        context=[research_task],
    )
    crew = Crew(
        name="fbbp_crewai_experiment",
        agents=[researcher, verifier],
        tasks=[research_task, verify_task],
        process=Process.sequential,
        memory=False,
        cache=False,
        share_crew=False,
        verbose=False,
    )
    output = crew.kickoff(inputs={"query": query})
    return CrewExperimentResult(
        crew_output=str(output.raw),
        task_outputs=[str(item.raw) for item in output.tasks_output],
        tool_calls=list(_ACTIVE_TOOL_CALLS),
        llm_calls=llm.call_log,
    )


class CrewAIRegistryTool(BaseTool):
    """Expose one registered FBBP capability as a CrewAI tool."""

    agent_name: str
    tool_name: str
    registry: AgentRegistry
    context: AgentContext
    step: dict[str, Any]
    run_key: str

    def _run(self, query: str) -> str:
        run = _ACTIVE_CREW_RUNS[self.run_key]
        step_context = AgentContext(
            task_id=self.context.task_id,
            trace_id=self.context.trace_id,
            query=self.context.query,
            case=self.context.case,
            completed_results=dict(run["step_results"]),
        )
        call = {"agent": self.agent_name, "tool": self.tool_name, "step_id": self.step["id"], "query": query}
        try:
            result = self.registry.invoke(self.agent_name, self.tool_name, step_context, self.step)
            run["step_results"][self.step["id"]] = result
            call.update({"status": "succeeded", "evidence_count": len(result.get("evidence_items") or [])})
            run["tool_calls"].append(call)
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as exc:
            call.update({"status": "failed", "error": str(exc)})
            run["tool_calls"].append(call)
            raise


def _build_crewai_llm(*, action_name: str, action_query: str, final_text: str) -> BaseLLM:
    """Use a configured CrewAI LLM or a deterministic local LLM for smoke runs."""
    model = os.getenv("FBBP_CREWAI_LLM_MODEL")
    if model:
        from crewai import LLM

        kwargs: dict[str, Any] = {
            "model": model,
            "temperature": float(os.getenv("FBBP_CREWAI_LLM_TEMPERATURE", "0")),
            "max_tokens": int(os.getenv("FBBP_CREWAI_LLM_MAX_TOKENS", "512")),
            "timeout": float(os.getenv("FBBP_CREWAI_LLM_TIMEOUT", "120")),
        }
        configured_base_url = os.getenv("FBBP_CREWAI_LLM_BASE_URL")
        if configured_base_url:
            kwargs["base_url"] = configured_base_url
        elif os.getenv("DEEPSEEK_API_KEY"):
            kwargs["base_url"] = "https://api.deepseek.com"
        configured_api_key = os.getenv("FBBP_CREWAI_LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY")
        if configured_api_key:
            kwargs["api_key"] = configured_api_key
        thinking = os.getenv("FBBP_CREWAI_LLM_THINKING")
        if thinking:
            kwargs["thinking"] = {"type": thinking}
        reasoning_effort = os.getenv("FBBP_CREWAI_LLM_REASONING_EFFORT")
        if reasoning_effort:
            kwargs["reasoning_effort"] = reasoning_effort
        return LLM(**kwargs)
    return DeterministicFixtureLLM(
        model="fbbp-deterministic-fixture",
        provider="fixture",
        action_name=action_name,
        action_query=action_query,
        final_text=final_text,
    )


def run_crewai_control_plane_case(case: dict[str, Any], *, registry: AgentRegistry) -> dict[str, Any]:
    """Run a production-shaped FBBP case with CrewAI Agent/Task/Crew objects."""
    query = str(case.get("query") or "")
    route = str(case.get("route") or "private_rag")
    task_id = str(case.get("task_id") or "crew_task")
    trace_id = str(case.get("trace_id") or "crew_trace")
    context = AgentContext(task_id=task_id, trace_id=trace_id, query=query, case=case)
    run_key = f"{task_id}:{trace_id}"
    run_state: dict[str, Any] = {"step_results": {}, "tool_calls": []}
    _ACTIVE_CREW_RUNS[run_key] = run_state

    route_spec = {
        "public_lookup": ("public_validation_agent", "public_science_lookup", "s1_public", "Public Validation Agent", "retrieve public biomedical evidence"),
        "query_compiler": ("query_compiler_agent", "query_compiler", "s1_compile", "Query Compiler Agent", "compile the supported structured query"),
        "private_rag": ("retrieval_agent", "private_rag", "s1_retrieval", "Private Retrieval Agent", "retrieve private FBBP evidence"),
    }
    first_agent, first_tool, first_step, first_role, first_goal = route_spec.get(route, route_spec["private_rag"])

    def crew_tool(agent_name: str, tool_name: str, step_id: str, description: str) -> CrewAIRegistryTool:
        return CrewAIRegistryTool(
            name=tool_name,
            description=description,
            agent_name=agent_name,
            tool_name=tool_name,
            registry=registry,
            context=context,
            step={"id": step_id, "agent": agent_name, "tool": tool_name, "top_k": case.get("top_k", 5), "filters": case.get("filters", [])},
            run_key=run_key,
        )

    retrieval_tool = crew_tool(first_agent, first_tool, first_step, f"{first_goal}. Return structured JSON with provenance or compiler diagnostics.")
    verifier_tool = crew_tool("evidence_verifier", "evidence_gate", "s2_verify", "Verify evidence coverage and identify unsupported claims.")
    report_tool = crew_tool("report_agent", "report_assembler", "s3_report", "Assemble a bounded report from completed results.")
    researcher = Agent(role=first_role, goal=first_goal, backstory="You preserve traceable structured results.", tools=[retrieval_tool], llm=_build_crewai_llm(action_name=first_tool, action_query=query, final_text=f"{first_goal.capitalize()} completed."), allow_delegation=False, max_iter=3, verbose=False)
    verifier = Agent(role="Evidence Gate Agent", goal="Verify evidence coverage and refusal policy.", backstory="You enforce evidence grounding.", tools=[verifier_tool], llm=_build_crewai_llm(action_name="evidence_gate", action_query="verify completed result", final_text="Evidence verification completed."), allow_delegation=False, max_iter=3, verbose=False)
    reporter = Agent(role="FBBP Report Agent", goal="Assemble the final bounded report.", backstory="You preserve provenance.", tools=[report_tool], llm=_build_crewai_llm(action_name="report_assembler", action_query="assemble verified report", final_text="Grounded report assembled."), allow_delegation=False, max_iter=3, verbose=False)
    retrieval_task = Task(description=f"For this request: {{query}}, {first_goal}. Use the assigned tool once.", expected_output="A structured result with provenance or compiler diagnostics.", agent=researcher)
    verify_task = Task(description="Review the preceding task. Use evidence_gate once and return its verification result.", expected_output="A structured evidence verification result.", agent=verifier, context=[retrieval_task])
    report_task = Task(description="Review the preceding outputs. Use report_assembler once and return the final report.", expected_output="A grounded report with status and evidence summary.", agent=reporter, context=[retrieval_task, verify_task])
    crew = Crew(name="fbbp_research_crewai", agents=[researcher, verifier, reporter], tasks=[retrieval_task, verify_task, report_task], process=Process.sequential, memory=False, cache=False, share_crew=False, verbose=False)
    try:
        output = crew.kickoff(inputs={"query": query})
        status = "succeeded" if len(run_state["tool_calls"]) == 3 and all(item.get("status") == "succeeded" for item in run_state["tool_calls"]) else "failed"
        configured_model = os.getenv("FBBP_CREWAI_LLM_MODEL")
        return {
            "status": status,
            "executor": {
                "name": "crewai",
                "mode": "sequential",
                "crew": "fbbp_research_crewai",
                "llm": {
                    "configured": bool(configured_model),
                    "model": configured_model or "fbbp-deterministic-fixture",
                    "base_url": os.getenv("FBBP_CREWAI_LLM_BASE_URL") if configured_model else None,
                    "api_key_present": bool(os.getenv("FBBP_CREWAI_LLM_API_KEY")) if configured_model else False,
                },
            },
            "task_id": task_id,
            "trace_id": trace_id,
            "plan": [{"id": first_step, "agent": first_agent, "tool": first_tool}, {"id": "s2_verify", "agent": "evidence_verifier", "tool": "evidence_gate"}, {"id": "s3_report", "agent": "report_agent", "tool": "report_assembler"}],
            "step_results": run_state["step_results"],
            "tool_calls": run_state["tool_calls"],
            "task_outputs": [str(item.raw) for item in output.tasks_output],
            "crew_output": str(output.raw),
            "evidence_items": [item for result in run_state["step_results"].values() for item in result.get("evidence_items", [])],
            "claims": [item for result in run_state["step_results"].values() for item in result.get("claims", [])],
        }
    finally:
        _ACTIVE_CREW_RUNS.pop(run_key, None)
