# Curated Release Manifest - 2026-08-23

This release keeps the public control-plane source, contracts, tests, runbooks, and reproducible configuration needed to inspect the FBBP Agent platform.

Included:

- `scripts/control_plane/`: orchestrator, Agent Registry, LangGraph workflow, A2A gateway/queue, CrewAI adapter, evidence verifier, replay harness, and benchmark runners.
- `contracts/`, `configs/`, `docs/`, `examples/`, `skills/`, `templates/`, and `tests/`.
- Public README, deployment files, readiness reports, and evaluation summaries.

Excluded by repository rules:

- `.env` files, credentials, tokens, local logs, caches, virtual environments, and frontend dependencies.
- Model weights/checkpoints, raw/private snapshots, generated run directories, tarballs, and temporary artifacts.

The release can be reproduced with the documented smoke/readiness commands after supplying local service credentials and data endpoints.
