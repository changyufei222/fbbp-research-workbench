from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.agent_registry import AgentContext  # noqa: E402
from control_plane.production_adapters import _evidence_rows, production_agent_registry  # noqa: E402


class ProductionAdapterTests(unittest.TestCase):
    def test_normalizes_real_mcp_payload_to_evidence_contract(self) -> None:
        rows = _evidence_rows({"ok": True, "result": {"results": [{"source": "cards.jsonl", "chunk_id": "r1", "content": "evidence"}]}}, tool="search_knowledge")
        self.assertEqual(rows[0]["id"], "search_knowledge:cards.jsonl:r1")
        self.assertEqual(rows[0]["content"], "evidence")

    def test_production_registry_falls_back_only_when_enabled(self) -> None:
        registry = production_agent_registry(allow_local_fallback=True)
        context = AgentContext("t", "tr", "INT-42", {"evidence_items": [{"id": "fixture"}]})
        with patch("control_plane.production_adapters._load_mcp_service", side_effect=RuntimeError("db unavailable")):
            result = registry.invoke("retrieval_agent", "private_rag", context, {"agent": "retrieval_agent", "tool": "private_rag"})
        self.assertEqual(result["evidence_items"][0]["id"], "fixture")

    def test_query_compiler_model_backend_is_selected_explicitly(self) -> None:
        registry = production_agent_registry(allow_local_fallback=False)
        context = AgentContext("t", "tr", "candidate_search: return candidates with humanization_status approved.", {})
        compiled = {"ok": True, "backend": "minimind_lora", "model_invoked": True, "normalized_plan": {"filters": []}, "latency_ms": 12.5}
        with patch.dict("os.environ", {"FBBP_QUERY_COMPILER_BACKEND": "minimind_lora"}, clear=False), patch(
            "control_plane.minimind_query_compiler_adapter.MiniMindQueryCompilerAdapter.compile", return_value=compiled
        ):
            result = registry.invoke("query_compiler_agent", "query_compiler", context, {"agent": "query_compiler_agent", "tool": "query_compiler"})
        self.assertTrue(result["diagnostics"]["model_invoked"])
        self.assertEqual(result["diagnostics"]["backend"], "minimind_lora")


if __name__ == "__main__":
    unittest.main()
