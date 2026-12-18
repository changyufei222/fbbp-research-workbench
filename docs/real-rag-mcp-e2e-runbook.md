# Real RAG/MCP E2E Runbook

This runbook starts the local formal stack and verifies the production adapter path:

```text
LangGraph control plane
        |
        v
MCP Streamable HTTP :8000
        |
        v
Formal Query Gateway :8001
        |
        v
PostgreSQL + pgvector :5432
```

## Prerequisites

- PostgreSQL 16 is running on `127.0.0.1:5432`.
- The `ragkb` database contains `rag_documents_bge_m3` with 1024-dimensional BGE-M3 vectors.
- `fbbp-mcp-rag-server/.venv` contains `psycopg[binary]`, `mcp`, `uvicorn`, and the local embedding dependencies.

The local BGE-M3 model is used for retrieval. The model API is only used when `include_answer=true` or when an LLM-backed rewrite/planner/reranker is explicitly enabled.

## Start

From PowerShell:

```powershell
<local_repo_path>\scripts\ensure_local_formal_pg_ready.ps1 `
  -PgHost 127.0.0.1 -PgPort 5432 -PgDatabase ragkb -PgUser ragkb -PgPassword ragkb

Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @(
  '-NoProfile', '-File',
  '<local_repo_path>\scripts\start_formal_gateway.ps1'
)

Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @(
  '-NoProfile', '-File',
  '<local_repo_path>\scripts\start_http_server.ps1',
  '-PgHost', '127.0.0.1', '-PgPort', '5432',
  '-PgDatabase', 'ragkb', '-PgUser', 'ragkb', '-PgPassword', 'ragkb',
  '-PgTable', 'rag_documents_bge_m3'
)
```

## MCP protocol smoke

```powershell
& <local_repo_path>\.venv\Scripts\python.exe `
  <local_repo_path>\scripts\probe_mcp_http.py
```

The probe initializes MCP, discovers the 14 tools, and calls `search_knowledge` with `include_answer=false` by default. Set `FBBP_PROBE_INCLUDE_ANSWER=true` for one generation smoke.

## Real control-plane run

```powershell
[Environment]::SetEnvironmentVariable('FBBP_AGENT_TRANSPORT', 'http', 'Process')
[Environment]::SetEnvironmentVariable('FBBP_MCP_HTTP_URL', 'http://127.0.0.1:8000/mcp', 'Process')
[Environment]::SetEnvironmentVariable('FBBP_PROJECT_ROOT', '<local_path_removed>', 'Process')

& <local_repo_path>\.venv\Scripts\python.exe `
  <local_repo_path>\scripts\control_plane\run_orchestrated_case.py `
  --query 'Keap1 monobody interaction evidence' `
  --route private_rag `
  --output <local_repo_path>\runs\control_plane\real_mcp_orchestrated_case_formal.json
```

The successful run produced a succeeded retrieval step, a succeeded public-validation step, a passed Evidence Gate, a grounded report, and A2A request/result envelopes. The formal provenance was `fbbp_private_v2026_04` / `local_formal` / `fbbp_formal_pgvector`.

## Verification

- MCP/RAG service tests: `88 passed`.
- Control-plane adapter/orchestrator/A2A tests: `18 passed`.
- One real `include_answer=true` call returned a grounded formal answer with evidence and provenance.
- The full 8 x 120 model benchmark, stability loops, and LoRA/DPO retraining remain intentionally excluded from this smoke run.
