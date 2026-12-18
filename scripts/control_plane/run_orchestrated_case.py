from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.crewai_adapter import run_crewai_control_plane_case
from control_plane.langgraph_workflow import run_research_graph
from control_plane.orchestrator import Orchestrator
from control_plane.agent_registry import default_agent_registry
from control_plane.production_adapters import production_agent_registry


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the FBBP multi-agent workflow with CrewAI by default.")
    parser.add_argument("--query", required=True)
    parser.add_argument("--route", default=None)
    parser.add_argument("--evidence-json", type=Path, default=None)
    parser.add_argument("--queue-root", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--adapter-mode", choices=("real", "fixture"), default="real")
    parser.add_argument("--executor", choices=("crewai", "legacy"), default="crewai", help="CrewAI is the default multi-agent runtime; legacy selects the LangGraph/A2A scheduler.")
    parser.add_argument("--allow-local-fallback", action="store_true")
    args = parser.parse_args()
    evidence = []
    if args.evidence_json:
        evidence = json.loads(args.evidence_json.read_text(encoding="utf-8"))
    case = {"query": args.query, "evidence_items": evidence, "task_id": f"task_{uuid4().hex}", "trace_id": f"trace_{uuid4().hex}"}
    if args.route:
        case["route"] = args.route
    registry = default_agent_registry() if args.adapter_mode == "fixture" else production_agent_registry(allow_local_fallback=args.allow_local_fallback)
    if args.executor == "crewai":
        state = run_crewai_control_plane_case(case, registry=registry)
    else:
        state = run_research_graph(case, orchestrator=Orchestrator(registry, queue_root=args.queue_root))
    payload = {key: value for key, value in state.items() if key not in {"case"}}
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if state.get("status") in {"succeeded", "partial"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
