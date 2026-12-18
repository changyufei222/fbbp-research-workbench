"""Lazy MiniMind + LoRA runtime for the Query Compiler agent.

The adapter intentionally keeps capability gating and validator-backed
execution in front of the model.  A checkpoint produces a candidate DSL
program; it never bypasses the registered-field contract.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw and raw.strip() else default


@dataclass(frozen=True)
class MiniMindRuntimeConfig:
    lab_root: Path
    upstream_root: Path
    save_dir: Path
    base_weight: str
    lora_weight: str
    hidden_size: int
    num_hidden_layers: int
    device: str
    max_new_tokens: int

    @classmethod
    def from_environment(cls, lab_root: Path) -> "MiniMindRuntimeConfig":
        upstream_default = lab_root.parent / "upstream-minimind-full"
        return cls(
            lab_root=lab_root,
            upstream_root=Path(os.getenv("FBBP_MINIMIND_UPSTREAM_ROOT", str(upstream_default))),
            save_dir=Path(os.getenv("FBBP_QUERY_COMPILER_CHECKPOINT_DIR", str(lab_root / "reports" / "checkpoints"))),
            base_weight=os.getenv("FBBP_QUERY_COMPILER_BASE_WEIGHT", "full_sft"),
            lora_weight=os.getenv("FBBP_QUERY_COMPILER_LORA_WEIGHT", "lora_v23"),
            hidden_size=_env_int("FBBP_QUERY_COMPILER_HIDDEN_SIZE", 768),
            num_hidden_layers=_env_int("FBBP_QUERY_COMPILER_NUM_LAYERS", 16),
            device=os.getenv("FBBP_QUERY_COMPILER_DEVICE", "cuda"),
            max_new_tokens=_env_int("FBBP_QUERY_COMPILER_MAX_NEW_TOKENS", 128),
        )


class MiniMindQueryCompilerAdapter:
    """Loads a MiniMind checkpoint only when the LangGraph route needs it."""

    def __init__(self, config: MiniMindRuntimeConfig) -> None:
        self.config = config
        self._model: Any | None = None
        self._tokenizer: Any | None = None
        self._torch: Any | None = None
        self._weight_path: Path | None = None
        self._adapter_path: Path | None = None

    def _ensure_import_roots(self) -> None:
        for path in (self.config.lab_root, self.config.upstream_root):
            rendered = str(path)
            if path.exists() and rendered not in sys.path:
                sys.path.insert(0, rendered)

    def _load(self) -> None:
        if self._model is not None:
            return
        self._ensure_import_roots()
        try:
            import torch
            from transformers import AutoTokenizer
            from model.model_lora import apply_lora, load_lora
            from model.model_minimind import MiniMindConfig, MiniMindForCausalLM
            from trainer.trainer_utils import get_model_params
            from query_compiler.eval_paths import resolve_base_weight_path, resolve_lora_weight_path
        except Exception as exc:  # pragma: no cover - depends on GPU workspace
            raise RuntimeError(f"MiniMind LoRA runtime imports failed: {exc}") from exc

        if self.config.device.startswith("cuda") and not torch.cuda.is_available():
            raise RuntimeError("MiniMind LoRA backend requires CUDA but no CUDA device is available")
        tokenizer_dir = self.config.upstream_root / "model"
        if not tokenizer_dir.exists():
            raise RuntimeError(f"MiniMind tokenizer directory is unavailable: {tokenizer_dir}")
        try:
            weight_path = resolve_base_weight_path(
                weight=self.config.base_weight,
                hidden_size=self.config.hidden_size,
                save_dir=self.config.save_dir,
                upstream_root=self.config.upstream_root,
                lab_root=self.config.lab_root,
            )
            adapter_path = resolve_lora_weight_path(
                lora_weight=self.config.lora_weight,
                hidden_size=self.config.hidden_size,
                save_dir=self.config.save_dir,
                lora_subdir="lora",
                lab_root=self.config.lab_root,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "MiniMind checkpoint is unavailable. Set FBBP_QUERY_COMPILER_CHECKPOINT_DIR "
                "or mount the trained base and LoRA weights on the GPU worker."
            ) from exc

        tokenizer = AutoTokenizer.from_pretrained(str(tokenizer_dir))
        model = MiniMindForCausalLM(
            MiniMindConfig(hidden_size=self.config.hidden_size, num_hidden_layers=self.config.num_hidden_layers)
        )
        model.load_state_dict(torch.load(weight_path, map_location=self.config.device), strict=True)
        apply_lora(model)
        load_lora(model, str(adapter_path))
        get_model_params(model, model.config)
        self._torch = torch
        self._model = model.eval().to(self.config.device)
        self._tokenizer = tokenizer
        self._weight_path = weight_path
        self._adapter_path = adapter_path

    def compile(self, request: str) -> dict[str, Any]:
        self._ensure_import_roots()
        from query_compiler.candidate_snapshot import build_candidate_snapshot
        from query_compiler.executor import execute_query_plan
        from query_compiler.prompting import build_compiler_messages
        from query_compiler.repair import finalize_prediction
        from query_compiler.request_capabilities import assess_request_capability

        policy = assess_request_capability(request)
        if policy["decision"] != "execute":
            return {
                "ok": True,
                "backend": "minimind_lora",
                "model_invoked": False,
                "decision": policy["decision"],
                "policy": policy,
                "normalized_plan": None,
                "validation_trace": None,
                "execution": None,
            }

        self._load()
        started = time.perf_counter()
        rendered = self._tokenizer.apply_chat_template(
            build_compiler_messages(request), tokenize=False, add_generation_prompt=True
        )
        inputs = self._tokenizer(rendered, return_tensors="pt", truncation=True)
        inputs = {key: value.to(self.config.device) for key, value in inputs.items()}
        with self._torch.no_grad():
            generated = self._model.generate(
                inputs=inputs["input_ids"],
                attention_mask=inputs["attention_mask"],
                max_new_tokens=self.config.max_new_tokens,
                do_sample=False,
                pad_token_id=self._tokenizer.pad_token_id,
                eos_token_id=self._tokenizer.eos_token_id,
            )
        first_answer = self._tokenizer.decode(
            generated[0][len(inputs["input_ids"][0]):], skip_special_tokens=True
        ).strip()
        finalized = finalize_prediction(first_answer=first_answer, original_request=request)
        trace = finalized["final_trace"]
        execution = execute_query_plan(finalized["final_plan"], build_candidate_snapshot()) if trace["schema_ok"] else None
        return {
            "ok": bool(trace["schema_ok"] and execution is not None),
            "backend": "minimind_lora",
            "model_invoked": True,
            "decision": "execute",
            "policy": policy,
            "first_answer": first_answer,
            "normalized_plan": finalized["final_plan"],
            "validation_trace": trace,
            "execution": execution,
            "used_repair": finalized["used_repair"],
            "used_projection": finalized["used_projection"],
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            "base_weight_path": str(self._weight_path),
            "lora_adapter_path": str(self._adapter_path),
        }
