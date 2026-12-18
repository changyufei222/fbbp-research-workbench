from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = REPO_ROOT / "scripts"
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.replay_harness import build_replay_manifest, compare_execution_traces, replay_case, replay_matrix, render_replay_matrix_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Build an auditable Control Plane replay manifest or compare two traces")
    parser.add_argument("--baseline-run-dir", required=True)
    parser.add_argument("--policy-version", default="control_plane.v1")
    parser.add_argument("--retrieval-strategy")
    parser.add_argument("--candidate-run-dir")
    parser.add_argument("--execute", action="store_true", help="re-run the recorded request through the local Control Plane")
    parser.add_argument("--matrix-strategies", help="comma-separated retrieval strategies for automatic replay matrix")
    parser.add_argument("--matrix-policies", help="comma-separated policy versions for automatic replay matrix")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    baseline_dir = Path(args.baseline_run_dir)
    manifest = build_replay_manifest(
        baseline_dir,
        policy_version=args.policy_version,
        retrieval_strategy=args.retrieval_strategy,
    )
    payload: dict[str, object] = {"manifest": manifest}
    if args.candidate_run_dir:
        baseline_trace_path = baseline_dir / "execution_trace.json"
        candidate_trace_path = Path(args.candidate_run_dir) / "execution_trace.json"
        baseline_trace = json.loads((baseline_trace_path if baseline_trace_path.exists() else baseline_dir / "run_record.json").read_text(encoding="utf-8"))
        candidate_trace = json.loads((candidate_trace_path if candidate_trace_path.exists() else Path(args.candidate_run_dir) / "run_record.json").read_text(encoding="utf-8"))
        payload["comparison"] = compare_execution_traces(baseline_trace, candidate_trace)
    if args.execute:
        replayed = replay_case(manifest)
        baseline_trace_path = baseline_dir / "execution_trace.json"
        baseline_trace = json.loads((baseline_trace_path if baseline_trace_path.exists() else baseline_dir / "run_record.json").read_text(encoding="utf-8"))
        payload["replay"] = replayed
        payload["comparison"] = compare_execution_traces(baseline_trace, replayed["candidate_trace"])
    if args.matrix_strategies or args.matrix_policies:
        matrix = replay_matrix(
            manifest,
            strategies=(args.matrix_strategies or "default").split(","),
            policy_versions=(args.matrix_policies or args.policy_version).split(","),
        )
        payload["replay_matrix"] = matrix
        payload["replay_matrix_report"] = render_replay_matrix_report(matrix)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "has_comparison": "comparison" in payload}, ensure_ascii=False))


if __name__ == "__main__":
    main()
