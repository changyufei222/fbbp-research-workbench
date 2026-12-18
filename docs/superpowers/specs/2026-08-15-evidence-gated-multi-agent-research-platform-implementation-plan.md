# Evidence-Gated Multi-Agent Research Platform: Release 1 Plan

## Milestone 1: Shared Contracts

1. Create `contracts/v1/` JSON Schemas for ResearchCase, ExecutionTrace,
   EvidenceItem, Claim, PlanStep, and ErrorEnvelope.
2. Add a Python contract package under the workbench and contract validation
   tests that consume sample RAG, MCP, and Query Compiler payloads.
3. Add `schema_version`, task/trace identity, status, error, and provenance
   adapters at control-plane integration boundaries.

Acceptance: every fixture validates, invalid evidence references fail, and
optional/required PlanStep behavior has unit coverage.

## Milestone 2: Retrieval and Evidence Gate

1. Add a retrieval strategy registry in `llm-rag-knowledge-base` for current
   dense, ILIKE lexical, weighted hybrid, PostgreSQL FTS, and RRF paths.
2. Preserve the fixed 800/120 loader and add parent-child record persistence.
3. Add original and single-rewrite request modes with deterministic fallback.
4. Add EvidenceGate and ClaimEvidenceVerifier inputs/outputs to the RAG service.
5. Add retrieval fixtures with gold evidence IDs and metric calculators.

Acceptance: strategies expose one normalized result shape; parent-child lookup
resolves parent context; low-evidence, entity-mismatch, conflict, and valid
evidence fixtures select deterministic gate actions.

## Milestone 3: Orchestrated Execution (Implemented)

1. Implemented in `scripts/control_plane/agent_registry.py`,
   `planner.py`, `orchestrator.py`, and `langgraph_workflow.py`.
2. Reuses the current router, executor registry, MCP service calls, A2A
   envelope, file queue, and run record integration points.
3. Implemented bounded DAG execution, dependency scheduling with bounded
   concurrency, per-agent tool permissions, cancellation, step timeout,
   retry, partial results, verification, and bounded reflection.
4. `run_orchestrated_case.py` provides a reproducible local runner. Replay
   manifest binding remains the next harness milestone.

Acceptance: success, retry, clarification, abstention, cancellation, and
partial-failure integration fixtures emit valid traces and terminal states.
Current evidence: `tests/test_orchestrator.py` passes 6/6 in the LangGraph
runtime; the full workbench suite passes 178/178.

The production adapter layer is implemented in
`scripts/control_plane/production_adapters.py`. It binds private retrieval to
`fbbp_mcp_server.service.search_knowledge`, public validation to the MCP
science lookup service, and Query Compiler to `query_compiler.demo.compile_demo`.
The adapter supports local Python service calls and Streamable HTTP MCP via
`FBBP_AGENT_TRANSPORT=http`. Real mode fails closed when the service runtime is
unavailable; fixture fallback requires the explicit `--allow-local-fallback`
flag.

## Milestone 4: Query Compiler and Harness

1. Add challenge-suite schema and independently authored case files in the lab.
2. Add rule/LoRA/DPO comparison runner with execution and rejection metrics.
3. Add end-to-end agent cases and aggregate retrieval, answer, system, and
abstention metrics in `llm-eval-benchmark`.
4. Add report manifests with dataset, model, policy, strategy, and contract
versions.

Acceptance: every challenge row has a terminal classification and report
denominator; evaluator failures remain separate from quality aggregates.

## Milestone 5: Serving Smoke and Release

1. Add an OpenAI-compatible vLLM adapter and fixed Qwen2.5-1.5B-Instruct smoke
   manifest for the RTX 4090 runtime.
2. Capture endpoint health, 40 completion outcomes, TTFT, throughput, p50/p95
   latency, and GPU memory.
3. Run repository regressions, contract tests, integration fixtures, and the
   selected low-cost benchmark matrix.
4. Publish a release report containing result artifacts and known environment
   prerequisites.

Acceptance: all required tests pass; vLLM claims remain conditional on a
completed smoke artifact from the target runtime.

## Implementation Order

Start with Milestone 1. Commit after each repository-level unit is testable.
Use the existing virtual environments and preserve the current smoke/readiness
paths as regression baselines.
