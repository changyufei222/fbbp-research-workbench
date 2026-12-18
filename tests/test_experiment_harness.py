from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.run_experiment_harness import HARNESS_VERSION, _load_manifest, run_harness  # noqa: E402


class ExperimentHarnessTests(unittest.TestCase):
    def test_fixture_matrix_records_config_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cases = root / "cases.jsonl"
            cases.write_text(
                '{"id":"case-1","query":"INT-42 evidence","task_family":"private_rag","expected_statuses":["succeeded"],"require_verification":true,"min_evidence_items":1,"expect_refusal":false,"evidence_items":[{"id":"ev-1"}]}\n',
                encoding="utf-8",
            )
            manifest_path = root / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "harness_version": HARNESS_VERSION,
                        "case_manifest": "cases.jsonl",
                        "baseline": "fixture_a",
                        "experiments": [
                            {"name": "fixture_a", "adapter_mode": "fixture", "environment": {"RETRIEVAL_STRATEGY": "dense_bge_m3"}, "case_defaults": {"top_k": 3}},
                            {"name": "fixture_b", "adapter_mode": "fixture", "environment": {"RETRIEVAL_STRATEGY": "rrf_hybrid"}, "case_defaults": {"top_k": 5}},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            payload = run_harness(
                _load_manifest(manifest_path),
                manifest_path=manifest_path,
                output_dir=root / "output",
                isolate_process=True,
            )

        self.assertEqual(len(payload["matrix"]), 2)
        self.assertEqual(payload["matrix"][0]["pass_rate"], 1.0)
        self.assertIn("delta_p95_latency_ms", payload["matrix"][1])

    def test_secret_environment_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "manifest.json"
            path.write_text(json.dumps({"harness_version": HARNESS_VERSION, "experiments": [{"name": "bad", "environment": {"OPENAI_API_KEY": "x"}}]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not permitted"):
                _load_manifest(path)


if __name__ == "__main__":
    unittest.main()
