from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from time import perf_counter


SCRIPTS_ROOT = Path(__file__).resolve().parent
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.crewai_adapter import run_crewai_experiment


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the bounded CrewAI FBBP experiment adapter")
    parser.add_argument("--query", default="What evidence is available for INT-42?")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--external", action="store_true", help="use the configured CrewAI LLM instead of the deterministic fixture")
    parser.add_argument("--require-external", action="store_true", help="fail when external CrewAI LLM configuration is absent")
    args = parser.parse_args()
    configured = bool(os.getenv("FBBP_CREWAI_LLM_MODEL") and (os.getenv("FBBP_CREWAI_LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY")))
    if args.require_external and not configured:
        payload = {
            "runtime": "CrewAI",
            "mode": "skipped_external_llm_not_configured",
            "accepted": False,
            "reason": "Set FBBP_CREWAI_LLM_MODEL, FBBP_CREWAI_LLM_BASE_URL and a provider API key in the environment.",
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"output": str(args.output), "accepted": False, "status": payload["mode"]}, ensure_ascii=False))
        return
    evidence = [{"id": "ev-int-42", "source": "crew-fixture.json", "content": "INT-42 binding evidence with provenance."}]
    started = perf_counter()
    result = run_crewai_experiment(args.query, evidence, external=args.external)
    payload = {
        "runtime": "CrewAI",
        "mode": "configured_external_llm" if args.external and configured else "offline_deterministic_fixture_llm",
        "process": "sequential",
        "agents": ["FBBP Evidence Researcher", "FBBP Claim Verifier"],
        "tasks": ["evidence_retrieval", "claim_verification"],
        "query": args.query,
        "crew_output": result.crew_output,
        "task_outputs": result.task_outputs,
        "tool_calls": result.tool_calls,
        "llm_calls": result.llm_calls,
        "latency_ms": round((perf_counter() - started) * 1000, 3),
        "accepted": bool(result.tool_calls and len(result.task_outputs) == 2),
        "external_llm_configured": configured,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(args.output), "accepted": payload["accepted"], "tool_calls": len(result.tool_calls)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
