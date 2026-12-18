from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.replay_harness import compare_execution_traces, replay_matrix  # noqa: E402


class ReplayHarnessTests(unittest.TestCase):
    def test_trace_comparison_reports_evidence_delta(self) -> None:
        result = compare_execution_traces(
            {"status": "succeeded", "primary_route": "private_rag", "evidence_items": [{}], "claims": []},
            {"status": "succeeded", "primary_route": "private_rag", "evidence_items": [{}, {}], "claims": [{}]},
        )
        self.assertEqual(result["evidence_count_delta"], 1)
        self.assertEqual(result["claim_count_delta"], 1)
        self.assertFalse(result["status_changed"])

    def test_replay_matrix_runs_each_policy_strategy_pair(self) -> None:
        calls: list[dict[str, object]] = []

        def runner(case: dict[str, object]) -> dict[str, object]:
            calls.append(case)
            return {
                "trace": {
                    "status": "succeeded",
                    "primary_route": case.get("route"),
                    "evidence_items": [{"id": str(case.get("retrieval_strategy"))}],
                    "claims": [],
                }
            }

        result = replay_matrix(
            {
                "request": {"case": {"route": "private_rag", "query": "q"}},
                "policy_version": "p0",
                "retrieval_strategy": "dense",
            },
            strategies=["dense", "rrf"],
            policy_versions=["p0", "p1"],
            runner=runner,
        )
        self.assertEqual(result["summary"]["row_count"], 4)
        self.assertEqual(result["summary"]["success_rate"], 1.0)
        self.assertEqual(len(calls), 4)
        self.assertEqual(result["rows"][3]["metrics"]["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
