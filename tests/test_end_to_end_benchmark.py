from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.run_end_to_end_benchmark import _load_cases, _percentile_95, render_markdown, run_benchmark  # noqa: E402


class EndToEndBenchmarkTests(unittest.TestCase):
    def test_fixture_manifest_runs_and_reports_aggregate_metrics(self) -> None:
        cases = _load_cases(REPO_ROOT / "benchmarks" / "agent_e2e_fixture_acceptance_v1.jsonl")
        with tempfile.TemporaryDirectory() as temp_dir:
            payload = run_benchmark(cases, adapter_mode="fixture", queue_root=Path(temp_dir) / "queue")

        self.assertEqual(payload["summary"]["total"], 12)
        self.assertEqual(payload["summary"]["benchmark_pass_rate"], 1.0)
        self.assertIn("private_rag", payload["summary"]["by_task_family"])
        self.assertIn("no_answer", payload["summary"]["by_task_family"])
        self.assertIn("P95 latency", render_markdown({**payload, "case_manifest": "fixture.jsonl"}))

    def test_manifest_rejects_duplicate_case_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "invalid.jsonl"
            path.write_text('{"id":"same","query":"a"}\n{"id":"same","query":"b"}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                _load_cases(path)

    def test_p95_uses_nearest_rank_for_small_suites(self) -> None:
        self.assertEqual(_percentile_95([62.0, 64.0, 997.0]), 997.0)


if __name__ == "__main__":
    unittest.main()
