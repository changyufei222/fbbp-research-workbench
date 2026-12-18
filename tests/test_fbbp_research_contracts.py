from __future__ import annotations

import sys
import unittest
from pathlib import Path
from uuid import uuid4


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from fbbp_research_contracts import (  # noqa: E402
    SCHEMA_VERSION,
    ContractValidationError,
    build_error_envelope,
    build_success_envelope,
    validate_execution_trace,
    validate_research_case,
)
from control_plane.run_record import build_execution_trace, initialize_run_record  # noqa: E402


class ResearchContractsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.task_id = str(uuid4())
        self.trace_id = str(uuid4())

    def test_research_case_requires_core_fields(self) -> None:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "task_id": self.task_id,
            "query": "Find evidence for PROT-00825",
            "task_family": "private_rag",
            "tags": ["challenge"],
        }
        self.assertEqual(validate_research_case(payload)["task_id"], self.task_id)

    def test_trace_resolves_supported_claim_evidence(self) -> None:
        trace = {
            "schema_version": SCHEMA_VERSION,
            "task_id": self.task_id,
            "trace_id": self.trace_id,
            "created_at_utc": "2026-08-15T00:00:00+00:00",
            "status": "succeeded",
            "plan": [{"id": "s1", "agent": "retrieval_agent", "purpose": "retrieve", "required": True, "depends_on": [], "status": "succeeded"}],
            "evidence_items": [{"id": "ev1", "source": "protein_cards.jsonl", "chunk_id": "protein-v2:PROT-00825", "retrieval_method": "dense_bge_m3", "entity_ids": ["PROT-00825"]}],
            "claims": [{"id": "c1", "text": "PROT-00825 is present", "support_status": "supported", "evidence_refs": ["ev1"]}],
        }
        self.assertEqual(validate_execution_trace(trace)["status"], "succeeded")

    def test_trace_rejects_unresolved_evidence_reference(self) -> None:
        trace = {
            "schema_version": SCHEMA_VERSION,
            "task_id": self.task_id,
            "trace_id": self.trace_id,
            "created_at_utc": "2026-08-15T00:00:00+00:00",
            "status": "succeeded",
            "plan": [],
            "evidence_items": [],
            "claims": [{"id": "c1", "text": "unsupported", "support_status": "supported", "evidence_refs": ["missing"]}],
        }
        with self.assertRaises(ContractValidationError):
            validate_execution_trace(trace)

    def test_envelopes_use_the_shared_identity(self) -> None:
        success = build_success_envelope(task_id=self.task_id, trace_id=self.trace_id, result={"answer": "ok"})
        failure = build_error_envelope(task_id=self.task_id, trace_id=self.trace_id, code="timeout", message="tool timeout", retryable=True, step_id="s1")
        self.assertTrue(success["ok"])
        self.assertEqual(failure["error"]["code"], "timeout")

    def test_legacy_run_record_exposes_a_valid_research_trace(self) -> None:
        run_record = initialize_run_record(
            "demo_run",
            {"query": "Find PROT-00825"},
            {"primary_route": "private_rag"},
            REPO_ROOT / ".pytest_tmp" / "contract_run",
        )
        trace = build_execution_trace(run_record)
        self.assertEqual(trace["status"], "planned")
        self.assertEqual(trace["primary_route"], "private_rag")


if __name__ == "__main__":
    unittest.main()
