from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))


@unittest.skipUnless(__import__("importlib").util.find_spec("crewai"), "CrewAI runtime is optional")
class CrewAIAdapterTests(unittest.TestCase):
    def test_sequential_crew_runs_real_agents_tasks_and_tool(self) -> None:
        from control_plane.crewai_adapter import run_crewai_experiment

        result = run_crewai_experiment(
            "What evidence is available for INT-42?",
            [{"id": "ev-int-42", "source": "fixture", "content": "INT-42 binding evidence."}],
        )

        self.assertEqual(len(result.task_outputs), 2)
        self.assertEqual(len(result.tool_calls), 1)
        self.assertEqual(result.tool_calls[0]["evidence_ids"], ["ev-int-42"])
        self.assertIn("verified conclusion", result.crew_output.casefold())

    def test_control_plane_case_uses_crewai_agents_and_registry_tools(self) -> None:
        from control_plane.agent_registry import default_agent_registry
        from control_plane.crewai_adapter import run_crewai_control_plane_case

        result = run_crewai_control_plane_case(
            {
                "query": "What evidence is available for INT-42?",
                "route": "private_rag",
                "evidence_items": [{"id": "ev-int-42", "source": "fixture", "content": "INT-42 binding evidence."}],
            },
            registry=default_agent_registry(),
        )

        self.assertEqual(result["executor"]["name"], "crewai")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual([call["tool"] for call in result["tool_calls"]], ["private_rag", "evidence_gate", "report_assembler"])
        self.assertEqual(result["step_results"]["s1_retrieval"]["evidence_items"][0]["id"], "ev-int-42")


if __name__ == "__main__":
    unittest.main()
