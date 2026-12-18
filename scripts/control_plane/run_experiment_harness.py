from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from control_plane.run_end_to_end_benchmark import _load_cases, render_markdown, run_benchmark


HARNESS_VERSION = "fbbp.agent-experiment-harness.v1"
_SECRET_ENVIRONMENT = {"OPENAI_API_KEY", "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "DATABASE_URL"}
_ALLOWED_ENVIRONMENT = {
    "EMBEDDING_PROVIDER",
    "EMBEDDING_MODEL",
    "EMBEDDING_DIM",
    "RETRIEVAL_MODE",
    "RETRIEVAL_STRATEGY",
    "RETRIEVAL_PROFILE",
    "RERANKER_ENABLED",
    "RERANKER_TOP_N",
    "HYBRID_VECTOR_WEIGHT",
    "HYBRID_KEYWORD_WEIGHT",
    "RRF_K",
    "ANSWER_MODE",
    "FBBP_AGENT_TRANSPORT",
    "FBBP_MCP_HTTP_URL",
}
_ALLOWED_CASE_DEFAULTS = {"top_k", "record_type", "filters", "mcp_transport", "verification_policy"}


def _load_manifest(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("harness manifest must be a JSON object")
    if payload.get("harness_version") != HARNESS_VERSION:
        raise ValueError(f"harness_version must be {HARNESS_VERSION}")
    experiments = payload.get("experiments")
    if not isinstance(experiments, list) or not experiments:
        raise ValueError("manifest requires a non-empty experiments array")
    names: set[str] = set()
    for item in experiments:
        if not isinstance(item, dict):
            raise ValueError("each experiment must be an object")
        name = str(item.get("name") or "").strip()
        if not name or name in names:
            raise ValueError("experiment names must be non-empty and unique")
        names.add(name)
        if item.get("adapter_mode", "real") not in {"real", "fixture"}:
            raise ValueError(f"experiment {name} has an invalid adapter_mode")
        environment = item.get("environment") or {}
        if not isinstance(environment, dict):
            raise ValueError(f"experiment {name} environment must be an object")
        for key, value in environment.items():
            if key not in _ALLOWED_ENVIRONMENT or key.upper() in _SECRET_ENVIRONMENT:
                raise ValueError(f"environment variable is not permitted in a committed harness manifest: {key}")
            if not isinstance(value, (str, int, float, bool)):
                raise ValueError(f"environment value for {key} must be scalar")
        defaults = item.get("case_defaults") or {}
        if not isinstance(defaults, dict) or set(defaults).difference(_ALLOWED_CASE_DEFAULTS):
            raise ValueError(f"experiment {name} contains unsupported case_defaults")
    return payload


@contextmanager
def _temporary_environment(values: dict[str, Any]) -> Iterator[None]:
    before = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            os.environ[key] = str(value)
        yield
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _configured_cases(cases: list[dict[str, Any]], defaults: dict[str, Any]) -> list[dict[str, Any]]:
    output = copy.deepcopy(cases)
    for case in output:
        for key, value in defaults.items():
            case.setdefault(key, value)
    return output


def _summary_row(name: str, payload: dict[str, Any], baseline: dict[str, Any] | None) -> dict[str, Any]:
    summary = payload["summary"]
    row = {
        "experiment": name,
        "total": summary["total"],
        "pass_rate": summary["benchmark_pass_rate"],
        "success_rate": summary["success_rate"],
        "abstention_rate": summary["abstention_rate"],
        "tool_error_rate": summary["tool_error_rate"],
        "p95_latency_ms": summary["p95_latency_ms"],
        "claim_coverage": summary["mean_claim_coverage"],
        "unsupported_claim_rate": summary["mean_unsupported_claim_rate"],
    }
    if baseline:
        row["delta_pass_rate"] = round(row["pass_rate"] - baseline["benchmark_pass_rate"], 6)
        row["delta_p95_latency_ms"] = round(row["p95_latency_ms"] - baseline["p95_latency_ms"], 3)
    return row


def render_harness_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# FBBP Agent Experiment Harness",
        "",
        f"- Harness version: `{payload['harness_version']}`",
        f"- Case manifest: `{payload['case_manifest']}`",
        f"- Baseline: `{payload['baseline']}`",
        "",
        "| Experiment | Pass rate | Success rate | Abstention | Tool errors | P95 latency | Claim coverage | Unsupported claims |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in payload["matrix"]:
        lines.append(
            f"| {row['experiment']} | {row['pass_rate']:.2%} | {row['success_rate']:.2%} | {row['abstention_rate']:.2%} | "
            f"{row['tool_error_rate']:.2%} | {row['p95_latency_ms']:.3f} ms | {row['claim_coverage']:.2%} | {row['unsupported_claim_rate']:.2%} |"
        )
    return "\n".join(lines) + "\n"


def _run_isolated_experiment(
    *,
    cases: list[dict[str, Any]],
    item: dict[str, Any],
    experiment_dir: Path,
) -> dict[str, Any]:
    """Run one profile in a fresh interpreter so runtime caches cannot leak."""
    experiment_dir.mkdir(parents=True, exist_ok=True)
    cases_path = experiment_dir / "cases.jsonl"
    cases_path.write_text("".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases), encoding="utf-8")
    result_path = experiment_dir / "result.json"
    report_path = experiment_dir / "report.md"
    command = [
        sys.executable,
        str(SCRIPTS_ROOT / "control_plane" / "run_end_to_end_benchmark.py"),
        "--cases",
        str(cases_path),
        "--adapter-mode",
        str(item.get("adapter_mode") or "real"),
        "--queue-root",
        str(experiment_dir / "a2a_queue"),
        "--output",
        str(result_path),
        "--markdown-output",
        str(report_path),
    ]
    if item.get("allow_local_fallback", False):
        command.append("--allow-local-fallback")
    environment = dict(os.environ)
    environment.update({key: str(value) for key, value in dict(item.get("environment") or {}).items()})
    completed = subprocess.run(command, env=environment, text=True, capture_output=True, check=False)
    if completed.returncode != 0 or not result_path.exists():
        raise RuntimeError(
            f"experiment {item['name']} failed with exit code {completed.returncode}: "
            f"{completed.stderr.strip() or completed.stdout.strip()}"
        )
    return json.loads(result_path.read_text(encoding="utf-8"))


def run_harness(
    manifest: dict[str, Any],
    *,
    manifest_path: Path,
    output_dir: Path,
    isolate_process: bool = False,
) -> dict[str, Any]:
    case_path = Path(manifest["case_manifest"])
    if not case_path.is_absolute():
        case_path = manifest_path.parent / case_path
    cases = _load_cases(case_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    experiments: list[dict[str, Any]] = []
    baseline_summary: dict[str, Any] | None = None
    baseline_name = str(manifest.get("baseline") or manifest["experiments"][0]["name"])

    for item in manifest["experiments"]:
        name = str(item["name"])
        configured_cases = _configured_cases(cases, dict(item.get("case_defaults") or {}))
        experiment_dir = output_dir / name
        if isolate_process:
            result = _run_isolated_experiment(cases=configured_cases, item=item, experiment_dir=experiment_dir)
        else:
            with _temporary_environment(dict(item.get("environment") or {})):
                result = run_benchmark(
                    configured_cases,
                    adapter_mode=str(item.get("adapter_mode") or "real"),
                    allow_local_fallback=bool(item.get("allow_local_fallback", False)),
                    queue_root=experiment_dir / "a2a_queue",
                )
        result.update(
            {
                "harness_version": HARNESS_VERSION,
                "experiment": name,
                "case_manifest": str(case_path),
                "environment": dict(item.get("environment") or {}),
                "case_defaults": dict(item.get("case_defaults") or {}),
            }
        )
        experiment_dir.mkdir(parents=True, exist_ok=True)
        (experiment_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (experiment_dir / "report.md").write_text(render_markdown(result), encoding="utf-8")
        if name == baseline_name:
            baseline_summary = result["summary"]
        experiments.append(result)

    rows = [_summary_row(str(item["experiment"]), item, baseline_summary) for item in experiments]
    return {
        "harness_version": HARNESS_VERSION,
        "case_manifest": str(case_path),
        "baseline": baseline_name,
        "run_manifest": {"source": str(manifest_path), "experiments": [{key: value for key, value in item.items() if key != "environment"} for item in manifest["experiments"]]},
        "matrix": rows,
        "experiments": experiments,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run locked multi-configuration Agent/RAG evaluation experiments.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = _load_manifest(args.manifest)
    payload = run_harness(manifest, manifest_path=args.manifest, output_dir=args.output_dir, isolate_process=True)
    (args.output_dir / "harness_summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output_dir / "harness_report.md").write_text(render_harness_markdown(payload), encoding="utf-8")
    print(json.dumps(payload["matrix"], ensure_ascii=False))


if __name__ == "__main__":
    main()
