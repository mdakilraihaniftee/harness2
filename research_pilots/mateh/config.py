"""Frozen collection settings; repetitions have independent cache directories."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .io import digest

ERRORS = (
    "MODEL_RUNTIME_ERROR",
    "GPU_OOM",
    "STEP_BUDGET_EXHAUSTED",
    "COMPOSER_PROTOCOL_INVALID",
    "CANDIDATE_GENERATION_FAILED",
    "CANDIDATE_EXECUTION_FAILED",
    "ARTIFACT_MISSING",
    "CHECKER_NOT_TRANSFERABLE",
    "BENCHMARK_DEPENDENCY_UNAVAILABLE",
    "HIDDEN_EVALUATION_UNAVAILABLE",
)


@dataclass(frozen=True)
class Settings:
    experiment_id: str
    mode: str = "parallel"
    k: int = 1
    profile: str = "local_qwen"
    prompt_pack: str = "native"
    protocol: str = "original"
    composer_steps: int = 24
    proposer_steps: int = 30
    solver_steps: int = 40
    max_concurrent_tasks: int = 1
    max_model_requests: int = 2
    timeout: int = 14400
    session_timeout: int = 1800
    gpu_allowlist: str = ""
    exclude_gpus: str = ""

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.experiment_id):
            raise ValueError("experiment ID must be a safe single path component")
        if self.profile != "local_qwen":
            raise ValueError("controlled cohort pins the Phase 7 local_qwen FP8 model")
        if self.mode not in ("parallel", "sequential") or self.k < 1:
            raise ValueError("invalid recursion setting")
        if self.protocol not in ("original", "clarified-v1"):
            raise ValueError("unknown protocol")
        if self.prompt_pack not in ("native", "adapt", "tts"):
            raise ValueError("unknown prompt pack")
        if (
            min(
                self.composer_steps,
                self.proposer_steps,
                self.solver_steps,
                self.max_concurrent_tasks,
                self.max_model_requests,
                self.timeout,
                self.session_timeout,
            )
            < 1
        ):
            raise ValueError("budgets and concurrency must be positive")

    @property
    def fingerprint(self):
        return digest(asdict(self))


def run_identity(settings: Settings, benchmark: str, task_id: str, seed: int) -> str:
    return digest([settings.fingerprint, benchmark, task_id, seed])[:24]
