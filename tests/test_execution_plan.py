from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.execution_plan import apply_execution_outcome, build_execution_plan  # noqa: E402


class ExecutionPlanTests(unittest.TestCase):
    def test_private_rag_plan_has_traceable_agent_steps(self) -> None:
        run_record = {"run_id": "run-1", "research_contract": {"task_id": "task-1"}}
        plan = build_execution_plan(run_record, {"query": "INT-42"}, {"primary_route": "private_rag"})
        self.assertEqual([step["agent"] for step in plan], ["retrieval_agent", "evidence_verifier", "report_agent"])
        self.assertTrue(all(step["required"] for step in plan))
        self.assertTrue(all(step["idempotency_key"].startswith("task-1:") for step in plan))

    def test_execution_outcome_records_tool_call(self) -> None:
        record = {
            "status": "succeeded",
            "executor": {"name": "query_private_rag.py", "mode": "subprocess"},
            "timings_ms": {"execution": 12.5},
            "errors": [],
            "result_summary": {"answer_preview": "answer"},
            "research_contract": {
                "plan": build_execution_plan(
                    {"run_id": "run-2", "research_contract": {"task_id": "task-2"}},
                    {"query": "INT-42"},
                    {"primary_route": "private_rag"},
                )
            },
        }
        outcome = apply_execution_outcome(record)
        self.assertEqual(outcome["research_contract"]["plan"][0]["status"], "succeeded")
        self.assertEqual(outcome["research_contract"]["tool_calls"][0]["executor"], "query_private_rag.py")

    def test_failed_evidence_verification_abstains_verifier_step(self) -> None:
        plan = build_execution_plan(
            {"run_id": "run-3", "research_contract": {"task_id": "task-3"}},
            {"query": "INT-42"},
            {"primary_route": "private_rag"},
        )
        outcome = apply_execution_outcome(
            {
                "status": "succeeded",
                "executor": {"name": "query_private_rag.py", "mode": "subprocess"},
                "timings_ms": {},
                "errors": [],
                "result_summary": {},
                "research_contract": {"plan": plan},
            },
            evidence_verification={"passed": False, "failure_reason": "missing_provenance"},
        )
        self.assertEqual(outcome["research_contract"]["plan"][1]["status"], "abstained")
        self.assertTrue(outcome["research_contract"]["reflection"]["triggered"])


if __name__ == "__main__":
    unittest.main()
