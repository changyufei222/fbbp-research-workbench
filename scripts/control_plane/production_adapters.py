from __future__ import annotations

import json
import os
import sys
import anyio
from pathlib import Path
from typing import Any

from control_plane.agent_registry import AgentContext, AgentRegistry, AgentSpec, default_agent_registry


def _repo_root() -> Path:
    configured = os.getenv("FBBP_PROJECT_ROOT") or os.getenv("FBTP_PROJECT_ROOT")
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[3]


def _add_import_root(path: Path) -> None:
    rendered = str(path)
    if path.exists() and rendered not in sys.path:
        sys.path.insert(0, rendered)


def _load_mcp_service():
    root = _repo_root()
    _add_import_root(root / "fbbp-mcp-rag-server" / "src")
    _add_import_root(root / "fbtp-mcp-rag-server" / "src")
    from fbbp_mcp_server import service  # type: ignore

    return service


def _evidence_rows(payload: dict[str, Any], *, tool: str) -> list[dict[str, Any]]:
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    rows = result.get("results") if isinstance(result, dict) else []
    if not isinstance(rows, list):
        rows = []
    output: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        source = str(row.get("source") or row.get("provenance", {}).get("source") or "unknown")
        chunk_id = str(row.get("chunk_id") or row.get("id") or f"{tool}_{index}")
        output.append(
            {
                "id": f"{tool}:{source}:{chunk_id}",
                "source": source,
                "chunk_id": chunk_id,
                "content": row.get("content") or row.get("excerpt") or row.get("text") or "",
                "score": row.get("score"),
                "tool": tool,
                "provenance": row.get("provenance") or payload.get("provenance") or {},
            }
        )
    return output


def _live_private_rag(context: AgentContext, step: dict[str, Any]) -> dict[str, Any]:
    transport = str(context.case.get("mcp_transport") or os.getenv("FBBP_AGENT_TRANSPORT", "local")).strip().lower()
    if transport == "http":
        return _live_private_rag_http(context, step)
    service = _load_mcp_service()
    retrieval_query = str(context.case.get("retrieval_query") or context.query)
    payload = service.search_knowledge(
        query=retrieval_query,
        top_k=int(context.case.get("top_k") or step.get("top_k") or os.getenv("FBBP_AGENT_TOP_K", "5")),
        record_type=context.case.get("record_type") or step.get("record_type"),
        filters=list(context.case.get("filters") or step.get("filters") or []),
        include_answer=False,
        include_evidence=True,
        answer_mode="extractive",
    )
    if not payload.get("ok"):
        error = payload.get("error") or {}
        raise RuntimeError(f"FBBP RAG search failed: {error.get('message') or error.get('code')}")
    return {
        "evidence_items": _evidence_rows(payload, tool="search_knowledge"),
        "answer": (payload.get("result") or {}).get("answer"),
        "diagnostics": {"adapter": "fbbp_mcp_rag_service", "transport": "local_service", "retrieval_query": retrieval_query, **(payload.get("diagnostics") or {})},
    }


def _extract_mcp_payload(tool_result: Any) -> dict[str, Any]:
    for content in getattr(tool_result, "content", []) or []:
        text = getattr(content, "text", None)
        if isinstance(text, str) and text.strip():
            return json.loads(text)
    raise RuntimeError("MCP tool result did not contain JSON text content")


def _live_private_rag_http(context: AgentContext, step: dict[str, Any]) -> dict[str, Any]:
    retrieval_query = str(context.case.get("retrieval_query") or context.query)

    async def call() -> dict[str, Any]:
        from mcp import ClientSession  # type: ignore
        from mcp.client.streamable_http import streamablehttp_client  # type: ignore

        url = os.getenv("FBBP_MCP_HTTP_URL", "http://127.0.0.1:8000/mcp")
        request = {
            "query": retrieval_query,
            "top_k": int(context.case.get("top_k") or step.get("top_k") or 5),
            "filters": list(context.case.get("filters") or step.get("filters") or []),
            "include_answer": False,
            "include_evidence": True,
            "answer_mode": "extractive",
        }
        async with streamablehttp_client(
            url,
            timeout=float(os.getenv("FBBP_MCP_CONNECT_TIMEOUT_SECONDS", "60")),
            sse_read_timeout=float(os.getenv("FBBP_MCP_READ_TIMEOUT_SECONDS", "600")),
        ) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool("search_knowledge", request)
        return _extract_mcp_payload(result)

    payload = anyio.run(call)
    if not payload.get("ok"):
        error = payload.get("error") or {}
        raise RuntimeError(f"HTTP MCP search failed: {error.get('message') or error.get('code')}")
    return {
        "evidence_items": _evidence_rows(payload, tool="search_knowledge"),
        "answer": (payload.get("result") or {}).get("answer"),
        "diagnostics": {"adapter": "fbbp_mcp_http", "transport": "streamable_http", "retrieval_query": retrieval_query, **(payload.get("diagnostics") or {})},
    }


def _live_public_lookup(context: AgentContext, step: dict[str, Any]) -> dict[str, Any]:
    service = _load_mcp_service()
    payload = service.search_pubmed_articles(context.query, retmax=int(step.get("top_k") or 5))
    if not payload.get("ok"):
        error = payload.get("error") or {}
        raise RuntimeError(f"PubMed lookup failed: {error.get('message') or error.get('code')}")
    return {
        "evidence_items": _evidence_rows(payload, tool="search_pubmed"),
        "diagnostics": {"adapter": "fbbp_mcp_science_service", "transport": "local_service", **(payload.get("diagnostics") or {})},
    }


def _live_query_compiler(context: AgentContext, _step: dict[str, Any]) -> dict[str, Any]:
    root = _repo_root() / "minimind-fbtp-lab"
    _add_import_root(root)
    from query_compiler.candidate_snapshot import build_candidate_snapshot  # type: ignore
    from query_compiler.demo import compile_demo  # type: ignore

    backend = os.getenv("FBBP_QUERY_COMPILER_BACKEND", "rule").strip().lower()
    if backend == "minimind_lora":
        from control_plane.minimind_query_compiler_adapter import MiniMindQueryCompilerAdapter, MiniMindRuntimeConfig

        compiled = MiniMindQueryCompilerAdapter(MiniMindRuntimeConfig.from_environment(root)).compile(context.query)
    elif backend == "rule":
        compiled = compile_demo(context.query, build_candidate_snapshot())
    else:
        raise RuntimeError(f"Unsupported Query Compiler backend: {backend}")
    if not compiled.get("ok"):
        return {"compiler_result": compiled, "claims": []}
    plan = compiled.get("normalized_plan") or {}
    return {
        "compiler_result": compiled,
        "claims": [{"claim_id": "compiled_plan", "text": json.dumps(plan, ensure_ascii=False), "evidence_refs": []}],
        "diagnostics": {
            "adapter": "minimind_query_compiler",
            "transport": "local_python",
            "backend": compiled.get("backend", backend),
            "model_invoked": bool(compiled.get("model_invoked", False)),
            "latency_ms": compiled.get("latency_ms"),
        },
    }


def production_agent_registry(*, allow_local_fallback: bool = False) -> AgentRegistry:
    """Build agents backed by the checked-out FBBP service repositories.

    The fallback keeps the orchestration contract testable when PostgreSQL or
    the MCP endpoint is unavailable. A production run should set
    ``allow_local_fallback=False`` to fail loudly on service misconfiguration.
    """

    fixture = default_agent_registry()
    live = AgentRegistry()

    def wrap(live_handler, fixture_agent: str, fixture_tool: str):
        def handler(context: AgentContext, step: dict[str, Any]) -> dict[str, Any]:
            try:
                return live_handler(context, step)
            except Exception:
                if not allow_local_fallback:
                    raise
                return fixture.invoke(fixture_agent, fixture_tool, context, step)

        return handler

    live.register(AgentSpec(
        "retrieval_agent",
        frozenset({"private_rag"}),
        wrap(_live_private_rag, "retrieval_agent", "private_rag"),
        timeout_seconds=float(os.getenv("FBBP_AGENT_RAG_TIMEOUT_SECONDS", "300")),
    ))
    live.register(AgentSpec("public_validation_agent", frozenset({"public_science_lookup"}), wrap(_live_public_lookup, "public_validation_agent", "public_science_lookup")))
    live.register(AgentSpec("query_compiler_agent", frozenset({"query_compiler"}), wrap(_live_query_compiler, "query_compiler_agent", "query_compiler")))
    live.register(fixture.get("evidence_verifier"))
    live.register(fixture.get("report_agent"))
    return live
