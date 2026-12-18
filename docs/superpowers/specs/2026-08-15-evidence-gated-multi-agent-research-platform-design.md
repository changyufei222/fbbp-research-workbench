# Evidence-Gated Multi-Agent Research Platform

## Goal

Upgrade the FBBP research workbench into an evidence-gated research agent
platform. The platform will plan research tasks, execute bounded specialist
agents, retrieve and verify evidence, abstain when evidence is inadequate, and
produce replayable evaluation artifacts.

The release combines the existing control plane, MCP tool service, RAG engine,
benchmark harness, and Query Compiler lab. It preserves the existing runnable
paths and adds versioned interfaces around them.

## Existing Foundations

The workbench already provides deterministic routing, run records, ReAct-style
traces, A2A envelopes, queue/retry/dead-letter behavior, and readiness checks.
The RAG engine already provides BGE-M3 dense retrieval, PostgreSQL pgvector,
ILIKE lexical retrieval, weighted hybrid merging, reranking, provenance, and
quality checks. The MCP service already exposes structured private and public
scientific tools. The Query Compiler already provides a JSON/DSL, validation,
execution, LoRA checkpoints, and DPO preference experiments. The benchmark
already provides a fixed 120-question RAGAS protocol.

## Scope

## Release Boundary

Release 1 is the 2-3 week deliverable. It ships one production-shaped path for
every required topic: shared contracts, rewrite, retrieval registry, evidence
gate, orchestrated execution, replay, Query Compiler challenge evaluation, and
vLLM smoke. It uses fixed-character and parent-child chunking, dense/ILIKE/FTS
retrieval, weighted hybrid, RRF, one bounded reflection action, and a single
supported serving model.

Release 2 extends the same interfaces with sentence-window and semantic
breakpoint chunking, additional embedding/index experiments, broader agent
roles, deeper DPO analysis, and the SGLang serving comparison. Release 2 has no
effect on Release 1 acceptance claims.

### 1. Shared Contracts

Define versioned JSON-serializable models shared by control-plane execution,
RAG, MCP adapters, replay, and evaluation:

- `ResearchCase`: input question, task family, expected entities, gold evidence,
  expected decision, and evaluation tags.
- `ExecutionTrace`: request, rewrite candidates, plan, steps, tool results,
  timings, reflection events, final result, and version metadata.
- `EvidenceItem`: source, chunk, provenance, entity IDs, retrieval scores,
  reranker score, and content preview.
- `Claim`: answer statement, evidence references, support score, support state,
  and uncertainty.
- `PlanStep`: id, owning agent, tool, dependencies, inputs, expected evidence,
  `required` boolean, completion state, retry count, idempotency key, and error.

Each object includes `schema_version`, `task_id`, and `trace_id` where relevant.

### Contract Rules

Schemas live in `fbbp-research-workbench/contracts/v1/` as JSON Schema files
and in a small `fbbp_research_contracts` Python package. Each dependent
repository imports the package through an editable workspace dependency during
development and validates its public boundary in contract tests. CI and release
artifacts pin a distributable contract-package version and record it in every
trace manifest.

All envelopes require `schema_version`, `task_id`, `trace_id`, `created_at_utc`,
and `status`. `status` uses `planned`, `running`, `succeeded`, `failed`,
`clarification_required`, `abstained`, `cancelled`, or `partial`. IDs use UUID
strings, and every `Claim.evidence_refs[]` must resolve to an `EvidenceItem.id`
inside the same trace.

Success envelopes use `{ok: true, result: ..., diagnostics: ...}`. Failure
envelopes use `{ok: false, error: {code, message, retryable, step_id},
diagnostics: ...}`. Schema changes add optional fields in a minor version;
required-field or semantic changes create a new major directory and retain
readers for the previous major version.

`PlanStep.required=true` means the coordinator needs a succeeded step before it
can report an answer. `required=false` permits a `partial` result with an
explicit missing-evidence entry. The stable idempotency key is
`trace_id:step_id`; `attempt` is stored separately as execution metadata and
never changes the deduplication key.

### 2. Retrieval Strategy Registry

Add a registry to the RAG repository with a common request and result contract.
Supported strategies and release tags:

- `dense_bge_m3` (Release 1): existing pgvector similarity search baseline.
- `ilike_lexical` (Release 1): existing PostgreSQL lexical baseline.
- `postgres_fts` (Release 1): PostgreSQL full-text search with explicit ranking.
- `weighted_hybrid` (Release 1): existing configurable dense/lexical weighting.
- `rrf_hybrid` (Release 1): reciprocal-rank fusion over dense and lexical rankings.

The registry records candidate counts, source ranks, fusion scores, filters,
latency, and degradation state. It keeps BGE-M3 reranking as a configurable
post-retrieval stage.

### 3. Query Rewrite and Chunking Experiments

Add query modes with release tags:

- `original` (Release 1): existing request text.
- `single_rewrite` (Release 1): normalized retrieval wording with preserved entities.
- `multi_query` (Release 2): two to three independent retrieval variants.
- `decomposition` (Release 2): entity, relation, and evidence subqueries for multi-hop work.

Every rewrite retains original entity IDs and constraints, records the model and
latency, and supports deterministic fallback when the rewrite service fails.

Add an ingestion/chunking registry with release tags:

- `fixed_char_800_120` (Release 1): existing reproducible baseline.
- `parent_child` (Release 1): child embeddings for recall and parent context for generation.
- `sentence_window` (Release 2): sentence-based children with neighboring context.
- `semantic_breakpoint` (Release 2): embedding-similarity topic boundaries.

Parent-child records include `parent_id`, `child_id`, parent content, child
content, and inherited provenance. Retrieval returns children and expands the
parent only after ranking.

### 4. Evidence Gate and Hallucination Controls

Introduce pre-generation `EvidenceGate` and post-generation
`ClaimEvidenceVerifier`.

The pre-generation gate evaluates context count, reranker score, score margin,
entity match, required field coverage, and evidence-type compatibility. It
selects one of:

- answer with evidence;
- retry with rewrite, larger candidate pool, or another strategy;
- public validation for a source conflict;
- clarification for incomplete intent;
- structured abstention with a machine-readable reason.

Generated answers use a structured intermediate contract containing answer text,
claims, evidence references, uncertainties, missing evidence, and abstention.
The post-generation verifier checks that each claim references retrieved
evidence and that cited entities, numeric values, sources, and table fields
exist in the evidence pack. A post-generation failure performs one configured
claim-repair/retrieval action, then emits structured abstention when the
reflection budget is exhausted. Only validated structured answers render to
Markdown.

The initial thresholds are configuration values. Benchmark calibration selects
final threshold and margin values from challenge-set quality curves rather than
hard-coding claims about safety.

### Gate Policy

`EvidenceGate` uses a versioned policy file containing `min_evidence_items`,
`min_rerank_score`, `min_score_margin`, `min_entity_match_rate`,
`min_required_field_coverage`, and `min_claim_support_rate`. A development
partition calibrates these values. A locked test partition evaluates the chosen
policy once per release. The test partition never participates in calibration.

Gate precedence is deterministic: no evidence, entity mismatch, required-field
failure, low score, then low margin. A passing pre-generation result requires
all configured checks. The post-generation verifier separately evaluates claim
support rate. A retry uses one action selected by this order:
structured filter, query rewrite, candidate-pool expansion, strategy switch,
public validation, then abstention. Each reflection iteration selects one action;
Release 1 permits at most two iterations per case.

### 5. Multi-Agent Orchestrator

Add an explicit bounded orchestrator to the workbench. It uses the existing
route decision and A2A envelope system, then executes a plan DAG through a
registry of specialist agents:

- `coordinator`: accepts the case and selects bounded task mode.
- `planner`: produces a validated `PlanStep` DAG.
- `retrieval_agent`: invokes private RAG and returns `EvidenceItem` values.
- `public_validation_agent`: invokes PubMed, UniProt, and PDB MCP tools.
- `query_compiler_agent`: compiles supported candidate requests and returns
  clarification or rejection artifacts for unsupported constraints.
- `evidence_verifier`: applies EvidenceGate and ClaimEvidenceVerifier.
- `report_agent`: renders validated results and trace links.

The execution engine resolves dependencies, enforces agent tool allowlists,
propagates task/trace identifiers, retries idempotent steps, and emits A2A child
task artifacts. A LangGraph state machine models:

`classify -> rewrite -> plan -> execute -> collect_evidence -> verify ->
retry | clarify | report`.

The state contains the shared contracts, current DAG step, tool results,
evidence, claims, verification result, and reflection count.

### Execution Policy

Release 1 allows a plan with at most six steps, depth two, and concurrency two.
Each step has an idempotency key of `trace_id:step_id`. Private RAG,
public MCP, and Query Compiler adapters receive configured deadlines; timeout
returns a typed retryable error. Each step receives one retry with bounded
backoff. The coordinator can cancel a queued or running trace. A failed required
step produces `failed`; a failed optional validation step produces `partial`
with explicit missing evidence; an exhausted evidence path produces `abstained`.

### 6. Reflection and Replay

Reflection maps verifier failures to bounded recovery actions:

- low evidence score: rewrite and re-retrieve;
- insufficient coverage: extend candidate pool or switch strategy;
- entity mismatch: normalize entity and apply structured filter;
- source conflict: obtain public validation and preserve the conflict;
- missing citation: rebuild the evidence bundle;
- unsupported DSL constraint: clarify or reject with supported fields.

Every reflection event records reason, failed checks, selected action, retry
count, and resolution. A replay runner accepts a stored `ResearchCase` or
`ExecutionTrace`, runs selected versions and strategies, and creates a
comparison report covering route, plan, tools, evidence, answer, quality, and
latency.

### Replay Manifest

A replay artifact contains case version, contract version, configuration hashes,
retrieval-index snapshot ID, chunking strategy, embedding model, reranker model,
planner/rewrite model and seed, policy version, source-code revision when
available, and captured tool responses. Private RAG replays use the captured
evidence pack or a named database snapshot. Public API replays consume captured
tool fixtures and report `replay_mode=captured`; live public calls report
`replay_mode=live` and remain explicitly time-dependent. Deterministic replay
acceptance always uses a manifest-bound trace or case bundle that contains the
captured private evidence and public tool fixtures.

### 7. Query Compiler Evaluation Upgrade

Retain the existing reserved template-based holdout as a regression gate.
Add a separately versioned challenge suite containing manually authored and
independently paraphrased requests across:

- natural expressions;
- compositional filters;
- ambiguous requests;
- unsupported fields;
- adversarial schema language;
- cross-language requests;
- execution-sensitive sorting and limits.

Evaluate rule baseline, LoRA, and DPO checkpoints with JSON validity, field F1,
plan validity, execution accuracy, result overlap@k, first-pass success,
repair/projection use, and unsupported-request rejection precision/recall.
Release 1 compares rule baseline, the existing SFT-initialized LoRA checkpoint,
and the DPO checkpoint. The workbench Query Compiler adapter receives a
model-backed execution mode in addition to the existing rule-baseline mode.

### 8. Evaluation Harness

Keep the fixed 120-question Direct/RAG protocol and add an end-to-end agent
challenge suite with normal retrieval, multi-hop research, conflicts,
no-answer cases, low-rerank cases, tool timeouts, citation-required questions,
unsupported DSL requests, and ambiguity.

Report retrieval metrics (Recall@K, MRR, nDCG, evidence coverage, context
precision), answer metrics (RAGAS answer relevancy, faithfulness, citation
coverage/correctness, unsupported-claim rate, abstention precision/recall), and
system metrics (route accuracy, plan completion, tool success, retry count,
p50/p95 latency, token/cost fields when metered).

Compare these configurations:

- Direct;
- baseline RAG;
- rewrite + retrieval strategy variants;
- evidence-gated RAG;
- evidence-gated agent;
- evidence-gated agent with reflection.

`Recall@K` measures the share of cases with one gold evidence ID in the first K
retrieved items. `MRR` is reciprocal rank of the first gold item. `nDCG` uses
graded relevance defined by the case file. Evidence coverage is the share of
gold evidence IDs represented in a retrieved evidence pack. Context precision
and faithfulness use RAGAS only on completed answer rows with valid contexts;
the report includes the eligible-row denominator. Citation coverage is the
fraction of generated claims carrying at least one resolving evidence reference.
Citation correctness is the fraction of cited claims whose referenced evidence
supports the labeled claim. Unsupported-claim rate is unsupported claims divided
by all generated claims. Route accuracy is expected-route matches divided by all
route-labeled cases. Plan completion is succeeded required steps divided by all
required steps. Tool success is successful attempts divided by completed tool
attempts. Abstention precision and recall use challenge cases labeled as
answerable or abstention-required. Tool error and evaluator error rows remain
separate from quality aggregates.

### 9. Model Serving

Add a serving adapter and benchmark schema for an OpenAI-compatible local model
service. Release 1 uses `Qwen2.5-1.5B-Instruct` on one NVIDIA RTX 4090 24 GB
runtime with CUDA available and a local or authenticated model artifact. The
vLLM smoke sends 20 sequential completions and four concurrent batches of five
completions using a fixed prompt/max-token manifest. It records health,
completion success, TTFT, tokens/second, p50/p95 latency, and GPU memory. A
passing smoke requires a healthy endpoint, 40 successful completions, and a
complete metrics artifact. Add an SGLang comparison only after the vLLM path is
reproducible. MiniMind serving uses a compatibility probe before it enters this
matrix.

## Repository Ownership

- `fbbp-research-workbench`: shared execution contracts, orchestrator, planner,
  agent registry, LangGraph state machine, verifier adapters, reflection,
  replay, integration tests, and documentation.
- `llm-rag-knowledge-base`: retrieval/chunking/rewrite registries, FTS/RRF,
  parent-child persistence, evidence-gate inputs, and retrieval metrics.
- `fbbp-mcp-rag-server`: MCP wrappers that expose tool diagnostics/provenance
  through the shared execution contract.
- `llm-eval-benchmark`: challenge-suite format, end-to-end runner, comparison
  reports, and metric aggregation.
- `minimind-fbtp-lab`: independent Query Compiler challenge suite, model-backed
  adapter, checkpoint comparisons, and result artifacts.

## Acceptance Criteria

- Existing readiness, MCP, RAG, benchmark, and Query Compiler tests remain
  green.
- Each new strategy and agent role has unit tests plus one integration test.
- A stored case replays deterministically when configured with deterministic
  rewrite and retrieval settings.
- Every final answer provides a trace link and evidence references, or a
  structured clarification/abstention reason.
- Benchmark reports distinguish successful answers, abstentions, tool errors,
  and verification failures.
- All headline metrics include dataset version, configuration, model version,
  evaluator, sample count, and run artifact path.
- Serving claims require a completed local smoke artifact and measured metrics.

Release 1 acceptance requires: contract validation for every cross-repository
boundary; deterministic replay of private-fixture cases; one success, retry,
clarification, abstention, cancellation, and partial-failure integration case;
metric output for every challenge row; and a vLLM health/completion/latency smoke
artifact. Quality improvements are reported only after locked-test execution.

## Delivery Sequence

Week 1: shared contracts, fixed/parent-child chunking registry, query rewrite,
FTS/RRF, retrieval metrics, and EvidenceGate.

Week 2: planner, orchestrator, agent registry, LangGraph execution, A2A child
tasks, claim verification, reflection, and replay.

Week 3: Query Compiler challenge suite, rule/LoRA/DPO comparison, vLLM smoke,
end-to-end harness, quality/latency/failure reports, and interview documentation.

Release 2: sentence-window and semantic-breakpoint chunking, expanded embedding
and pgvector index studies, SGLang comparison, and broader model-checkpoint
analysis.

## Constraints

- Preserve existing runnable baselines before introducing strategy variants.
- Report only measurements produced by versioned artifacts.
- Keep LLM planner and reflection actions bounded by schemas, tool allowlists,
  retry limits, and explicit fallbacks.
- Maintain provenance through ingestion, retrieval, tool execution, generation,
  verification, replay, and evaluation.
