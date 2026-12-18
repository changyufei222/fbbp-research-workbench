from __future__ import annotations

from typing import Any


_ROUTE_STEPS: dict[str, list[dict[str, Any]]] = {
    "private_rag": [
        {"agent": "retrieval_agent", "tool": "private_rag", "purpose": "Retrieve private FBBP evidence.", "expected_evidence": ["private_knowledge"]},
        {"agent": "evidence_verifier", "tool": "evidence_gate", "purpose": "Check evidence sufficiency and provenance.", "expected_evidence": ["provenance"]},
        {"agent": "report_agent", "tool": "report_assembler", "purpose": "Assemble an evidence-grounded response.", "expected_evidence": []},
    ],
    "public_lookup": [
        {"agent": "public_validation_agent", "tool": "public_science_lookup", "purpose": "Retrieve public scientific evidence.", "expected_evidence": ["pubmed_or_uniprot_or_pdb"]},
        {"agent": "evidence_verifier", "tool": "evidence_gate", "purpose": "Check public-source provenance.", "expected_evidence": ["provenance"]},
        {"agent": "report_agent", "tool": "report_assembler", "purpose": "Assemble the validated response.", "expected_evidence": []},
    ],
    "formal_case": [
        {"agent": "research_case_agent", "tool": "formal_case_runner", "purpose": "Run the registered research case.", "expected_evidence": ["case_artifacts"]},
        {"agent": "evidence_verifier", "tool": "readiness_checks", "purpose": "Verify required artifacts and readiness checks.", "expected_evidence": ["readiness_report"]},
        {"agent": "report_agent", "tool": "report_assembler", "purpose": "Summarize the formal case result.", "expected_evidence": []},
    ],
    "batch_eval": [
        {"agent": "evaluation_agent", "tool": "batch_eval_runner", "purpose": "Run the selected evaluation batch.", "expected_evidence": ["evaluation_rows"]},
        {"agent": "report_agent", "tool": "metric_report", "purpose": "Summarize metrics and failures.", "expected_evidence": []},
    ],
    "report_generation": [
        {"agent": "report_agent", "tool": "report_loader", "purpose": "Load and render the requested report.", "expected_evidence": ["report_artifact"]},
    ],
    "fallback_general": [
        {"agent": "coordinator", "tool": "fallback_handler", "purpose": "Return a bounded fallback response.", "expected_evidence": []},
    ],
}


def build_execution_plan(run_record: dict[str, Any], request: dict[str, Any], route_decision: dict[str, Any]) -> list[dict[str, Any]]:
    route = str(route_decision.get("primary_route") or "fallback_general")
    task_id = str((run_record.get("research_contract") or {}).get("task_id") or run_record.get("run_id") or "task")
    template = _ROUTE_STEPS.get(route, _ROUTE_STEPS["fallback_general"])
    plan: list[dict[str, Any]] = []
    for index, definition in enumerate(template, start=1):
        step_id = f"s{index}_{definition['agent']}"
        plan.append(
            {
                "id": step_id,
                "agent": definition["agent"],
                "tool": definition["tool"],
                "purpose": definition["purpose"],
                "depends_on": [plan[-1]["id"]] if plan else [],
                "required": True,
                "expected_evidence": definition["expected_evidence"],
                "idempotency_key": f"{task_id}:{step_id}",
                "status": "planned",
                "request_refs": {
                    "query": request.get("query"),
                    "case_path": request.get("case_path"),
                    "batch_path": request.get("batch_path"),
                },
            }
        )
    return plan


def update_execution_plan(
    plan: list[dict[str, Any]], *, final_status: str, executor: dict[str, Any], result_summary: dict[str, Any],
    evidence_verification: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if final_status == "dry_run":
        return [
            {
                **item,
                "status": "planned",
                "tool_execution": {"executor": executor.get("name"), "mode": "dry_run", "result_status": final_status},
            }
            for item in plan
        ]
    successful = final_status in {"succeeded", "partial", "dry_run"}
    updated: list[dict[str, Any]] = []
    for index, item in enumerate(plan):
        step = dict(item)
        if index == 0:
            step["status"] = "succeeded" if successful else "failed"
            step["tool_execution"] = {
                "executor": executor.get("name"),
                "mode": executor.get("mode"),
                "result_status": final_status,
            }
        elif step.get("agent") == "evidence_verifier":
            passed = bool((evidence_verification or {}).get("passed"))
            step["status"] = "succeeded" if successful and passed else "abstained"
            step["verification"] = evidence_verification or {"passed": False, "failure_reason": "not_run"}
        elif successful and all(previous.get("status") == "succeeded" for previous in updated):
            step["status"] = "succeeded"
            step["tool_execution"] = {"mode": "control_plane_postprocess", "result_status": final_status}
        else:
            step["status"] = "cancelled"
        updated.append(step)
    return updated


def build_tool_call_record(plan: list[dict[str, Any]], executor: dict[str, Any], timings_ms: dict[str, float], errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not plan:
        return []
    return [
        {
            "step_id": plan[0]["id"],
            "agent": plan[0]["agent"],
            "tool": plan[0]["tool"],
            "executor": executor.get("name"),
            "input": plan[0].get("request_refs", {}),
            "latency_ms": timings_ms.get("execution"),
            "status": plan[0].get("status"),
            "errors": errors,
        }
    ]


def apply_execution_outcome(run_record: dict[str, Any], *, evidence_verification: dict[str, Any] | None = None) -> dict[str, Any]:
    updated = dict(run_record)
    contract = dict(updated.get("research_contract") or {})
    executor = updated.get("executor") if isinstance(updated.get("executor"), dict) else {}
    timings = updated.get("timings_ms") if isinstance(updated.get("timings_ms"), dict) else {}
    errors = updated.get("errors") if isinstance(updated.get("errors"), list) else []
    plan = update_execution_plan(
        list(contract.get("plan") or []),
        final_status=str(updated.get("status") or "failed"),
        executor=executor,
        result_summary=updated.get("result_summary") if isinstance(updated.get("result_summary"), dict) else {},
        evidence_verification=evidence_verification,
    )
    contract["plan"] = plan
    contract["tool_calls"] = build_tool_call_record(plan, executor, timings, errors)
    contract["reflection"] = {
        "triggered": bool(errors) or not bool((evidence_verification or {}).get("passed", True)),
        "failed_checks": [str(item.get("message") or item.get("error") or "execution_error") for item in errors]
        + ([] if (evidence_verification or {}).get("passed", True) else [str((evidence_verification or {}).get("failure_reason") or "evidence_verification_failed")]),
        "selected_action": "inspect_errors_or_retry" if errors else ("strategy_switch_or_clarify" if not bool((evidence_verification or {}).get("passed", True)) else "finalize_report"),
        "retry_count": 0,
        "final_resolution": str(updated.get("status") or "unknown"),
    }
    updated["research_contract"] = contract
    return updated
