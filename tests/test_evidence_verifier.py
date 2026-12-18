from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.evidence_verifier import verify_claim_evidence  # noqa: E402


class EvidenceVerifierTests(unittest.TestCase):
    def test_claim_level_coverage_and_unsupported_rate(self) -> None:
        result = verify_claim_evidence(
            [
                {"claim_id": "c1", "text": "supported", "evidence_refs": ["ev1"], "confidence": 0.9},
                {"claim_id": "c2", "text": "unsupported", "evidence_refs": ["missing"], "confidence": 0.8},
            ],
            [{"id": "ev1", "source": "source-a", "chunk_id": "chunk-a"}],
            policy={"min_claim_coverage": 0.5, "max_unsupported_claim_rate": 0.5, "min_confidence": 0.7},
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["claim_coverage"], 0.5)
        self.assertEqual(result["unsupported_claim_rate"], 0.5)

    def test_low_confidence_claim_is_refused(self) -> None:
        result = verify_claim_evidence(
            [{"claim_id": "c1", "evidence_refs": ["ev1"], "confidence": 0.2}],
            [{"id": "ev1"}],
            policy={"min_confidence": 0.7},
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["refusal_reason"], "low_confidence_claim")


if __name__ == "__main__":
    unittest.main()
