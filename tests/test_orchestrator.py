from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.agent_registry import AgentRegistry, AgentSpec, ToolPermissionError, default_agent_registry  # noqa: E402
from control_plane.orchestrator import Orchestrator, OrchestratorConfig  # noqa: E402
from control_plane.planner import PlanValidationError, validate_plan  # noqa: E402


def _queue_config(root: Path) -> dict[str, object]:
    return {
        "queue_backend": "file",
        "queue_root": str(root),
        "max_attempts": 1,
        "backoff_seconds": 0,
        "lease_seconds": 60,
        "push_notifications": {"enabled": False},
    }


class OrchestratorTests(unittest.TestCase):
    def test_planner_rejects_unknown_tool_and_cycles(self) -> None:
        registry = default_agent_registry()
        with self.assertRaises(ToolPermissionError):
            validate_plan(
                [{"id": "s1", "agent": "retrieval_agent", "tool": "report_assembler", "depends_on": []}],
                registry,
            )
        with self.assertRaises(PlanValidationError):
            validate_plan(
                [
                    {"id": "s1", "agent": "retrieval_agent", "tool": "private_rag", "depends_on": ["s2"]},
                    {"id": "s2", "agent": "evidence_verifier", "tool": "evidence_gate", "depends_on": ["s1"]},
                ],
                registry,
            )

    def test_success_runs_parallel_a2a_steps_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = Orchestrator(queue_root=Path(temp_dir) / "queue")
            engine._queue_config = _queue_config(Path(temp_dir) / "queue")
            trace = engine.execute_plan(
                {"query": "INT-42 evidence", "route": "private_rag", "evidence_items": [{"id": "ev1", "source": "formal.csv", "chunk_id": "row1"}]},
                engine.plan({"query": "INT-42 evidence", "route": "private_rag"}, task_id="task-success"),
                task_id="task-success",
                trace_id="trace-success",
            )

        self.assertEqual(trace["status"], "succeeded")
        self.assertEqual(len(trace["a2a_envelopes"]), 8)
        self.assertEqual({item["message_type"] for item in trace["a2a_envelopes"]}, {"child_run_request", "child_run_result"})
        self.assertTrue(all(item["status"] in {"requested", "succeeded"} for item in trace["a2a_envelopes"]))

    def test_step_failure_retries_and_records_attempt(self) -> None:
        attempts = {"count": 0}

        def flaky(_context, _step):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("temporary tool failure")
            return {"evidence_items": [{"id": "ev1", "source": "x", "chunk_id": "1"}]}

        base = default_agent_registry()
        base._agents["retrieval_agent"] = AgentSpec("retrieval_agent", frozenset({"private_rag"}), flaky, max_retries=1)
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = Orchestrator(base, queue_root=Path(temp_dir) / "queue")
            trace = engine.execute_plan(
                {"query": "retry", "route": "private_rag", "evidence_items": []},
                engine.plan({"query": "retry", "route": "private_rag"}, task_id="task-retry"),
                task_id="task-retry",
                trace_id="trace-retry",
            )

        self.assertEqual(attempts["count"], 2)
        self.assertEqual(trace["status"], "succeeded")
        self.assertEqual(trace["plan"][0]["retry_count"], 1)
        self.assertEqual(len(trace["a2a_envelopes"]), 10)

    def test_timeout_fails_required_step(self) -> None:
        def slow(_context, _step):
            time.sleep(0.08)
            return {"evidence_items": []}

        base = default_agent_registry()
        base._agents["retrieval_agent"] = AgentSpec("retrieval_agent", frozenset({"private_rag"}), slow, timeout_seconds=0.01, max_retries=0)
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = Orchestrator(base, queue_root=Path(temp_dir) / "queue")
            trace = engine.execute_plan(
                {"query": "timeout", "route": "private_rag"},
                engine.plan({"query": "timeout", "route": "private_rag"}, task_id="task-timeout"),
                task_id="task-timeout",
                trace_id="trace-timeout",
            )

        self.assertEqual(trace["status"], "failed")
        self.assertEqual(trace["step_results"]["s1_retrieval"]["error"]["code"], "step_timeout")

    def test_optional_agent_failure_produces_partial_trace(self) -> None:
        def public_failure(_context, _step):
            raise RuntimeError("public API unavailable")

        base = default_agent_registry()
        base._agents["public_validation_agent"] = AgentSpec("public_validation_agent", frozenset({"public_science_lookup"}), public_failure, max_retries=0)
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = Orchestrator(base, queue_root=Path(temp_dir) / "queue")
            trace = engine.execute_plan(
                {"query": "partial", "route": "private_rag", "evidence_items": [{"id": "ev1", "source": "x", "chunk_id": "1"}]},
                engine.plan({"query": "partial", "route": "private_rag"}, task_id="task-partial"),
                task_id="task-partial",
                trace_id="trace-partial",
            )

        self.assertEqual(trace["status"], "partial")
        self.assertEqual(trace["step_results"]["s2_public"]["status"], "failed")
        self.assertEqual(trace["step_results"]["s3_verify"]["status"], "succeeded")

    def test_cancelled_trace_has_terminal_cancelled_status(self) -> None:
        cancel_event = threading.Event()
        cancel_event.set()
        with tempfile.TemporaryDirectory() as temp_dir:
            engine = Orchestrator(queue_root=Path(temp_dir) / "queue")
            trace = engine.execute_plan(
                {"query": "cancel", "route": "private_rag"},
                engine.plan({"query": "cancel", "route": "private_rag"}, task_id="task-cancel"),
                task_id="task-cancel",
                trace_id="trace-cancel",
                cancel_event=cancel_event,
            )
        self.assertEqual(trace["status"], "cancelled")


class LangGraphWorkflowTests(unittest.TestCase):
    @unittest.skipUnless(__import__("importlib").util.find_spec("langgraph"), "langgraph runtime is optional")
    def test_full_langgraph_path_reaches_report(self) -> None:
        from control_plane.langgraph_workflow import run_research_graph

        with tempfile.TemporaryDirectory() as temp_dir:
            engine = Orchestrator(queue_root=Path(temp_dir) / "queue")
            state = run_research_graph(
                {"query": "INT-42 evidence", "evidence_items": [{"id": "ev1", "source": "formal.csv", "chunk_id": "row1"}]},
                orchestrator=engine,
            )

        self.assertEqual(state["status"], "succeeded")
        self.assertEqual(state["route"], "private_rag")
        self.assertIn("verification", state)
        self.assertIn("report", state)
        self.assertEqual([item["reflection_reason"] for item in state.get("reflection_events", [])], [])


if __name__ == "__main__":
    unittest.main()
