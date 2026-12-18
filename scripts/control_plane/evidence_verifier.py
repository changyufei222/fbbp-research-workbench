from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _load_primary_payload(artifacts: dict[str, Any]) -> dict[str, Any]:
    path = Path(str(artifacts.get("primary_output_json") or ""))
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def verify_claim_evidence(
    claims: list[dict[str, Any]],
    evidence_items: list[dict[str, Any]],
    *,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify every claim against concrete evidence references.

    References may use an evidence id, source, or chunk id. The result is
    serializable and is suitable for both pre-report gating and benchmark rows.
    """
    policy = policy or {}
    min_coverage = float(policy.get("min_claim_coverage", 1.0))
    max_unsupported = float(policy.get("max_unsupported_claim_rate", 0.0))
    min_confidence = float(policy.get("min_confidence", 0.0))
    evidence_keys: dict[str, str] = {}
    for item in evidence_items:
        evidence_id = str(item.get("id") or "")
        for value in (evidence_id, item.get("source"), item.get("chunk_id")):
            if value:
                evidence_keys[str(value)] = evidence_id or str(value)
    results: list[dict[str, Any]] = []
    for index, claim in enumerate(claims):
        refs = [str(ref) for ref in (claim.get("evidence_refs") or claim.get("citation_refs") or claim.get("citations") or [])]
        matched = sorted({evidence_keys[ref] for ref in refs if ref in evidence_keys})
        try:
            confidence = float(claim.get("confidence", claim.get("support_score", 1.0)))
        except (TypeError, ValueError):
            confidence = 0.0
        results.append({
            **claim,
            "claim_index": index,
            "matched_evidence_refs": matched,
            "supported": bool(matched),
            "confidence": confidence,
        })
    claim_count = len(results)
    supported = sum(bool(item["supported"]) for item in results)
    unresolved = [item for item in results if not item["supported"]]
    low_confidence = [item for item in results if item["confidence"] < min_confidence]
    coverage = supported / claim_count if claim_count else (1.0 if evidence_items else 0.0)
    unsupported_rate = len(unresolved) / claim_count if claim_count else 0.0
    checks = {
        "claim_coverage": coverage >= min_coverage,
        "unsupported_claim_rate": unsupported_rate <= max_unsupported,
        "confidence_threshold": not low_confidence,
    }
    passed = all(checks.values())
    if not claims:
        reason = None
    elif low_confidence:
        reason = "low_confidence_claim"
    elif unresolved:
        reason = "unsupported_claim"
    elif coverage < min_coverage:
        reason = "claim_coverage_below_threshold"
    else:
        reason = None
    return {
        "passed": passed,
        "refused": not passed,
        "claim_count": claim_count,
        "supported_claim_count": supported,
        "claim_coverage": round(coverage, 6),
        "unsupported_claim_rate": round(unsupported_rate, 6),
        "min_observed_confidence": round(min((item["confidence"] for item in results), default=1.0), 6),
        "unsupported_claims": unresolved,
        "low_confidence_claims": low_confidence,
        "claim_results": results,
        "checks": checks,
        "policy": {"min_claim_coverage": min_coverage, "max_unsupported_claim_rate": max_unsupported, "min_confidence": min_confidence},
        "failure_reason": reason,
        "refusal_reason": reason if not passed else None,
    }


def verify_execution_evidence(run_record: dict[str, Any]) -> dict[str, Any]:
    artifacts = run_record.get("artifacts") if isinstance(run_record.get("artifacts"), dict) else {}
    payload = _load_primary_payload(artifacts)
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    raw_results = result.get("results") if isinstance(result, dict) and isinstance(result.get("results"), list) else []
    evidence_items: list[dict[str, Any]] = []
    for index, item in enumerate(raw_results):
        if not isinstance(item, dict) or not item.get("source") or not item.get("chunk_id"):
            continue
        evidence_items.append(
            {
                "id": f"evidence_{index + 1}",
                "source": str(item["source"]),
                "chunk_id": str(item["chunk_id"]),
                "retrieval_method": str(((result.get("diagnostics") or {}).get("retrieval_strategy") or "retrieval")),
                "entity_ids": [],
                "content": str(item.get("excerpt") or item.get("matched_excerpt") or ""),
            }
        )
    route = str(run_record.get("primary_route") or "")
    requires_retrieval_evidence = route == "private_rag"
    raw_claims = result.get("claims") if isinstance(result, dict) and isinstance(result.get("claims"), list) else []
    claim_verification = verify_claim_evidence(raw_claims, evidence_items, policy=run_record.get("verification_policy"))
    gate = result.get("evidence_gate") if isinstance(result, dict) else None
    gate_passed = not isinstance(gate, dict) or bool(gate.get("passed"))
    checks = {
        "primary_output_present": bool(payload),
        "retrieval_evidence_present": bool(evidence_items) if requires_retrieval_evidence else True,
        "pre_generation_gate_passed": gate_passed,
        "claim_evidence_verification_passed": claim_verification["passed"],
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "evidence_items": evidence_items,
        "gate": gate,
        "claim_verification": claim_verification,
        "failure_reason": None if all(checks.values()) else "evidence_verification_failed",
    }
