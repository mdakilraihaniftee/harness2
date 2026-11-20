"""Phase 7: self-hosted Qwen composer experiments (local-only, zero hosted inference)."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PHASE7 = Path(__file__).resolve().parent
RESULTS = PHASE7 / "results"
TRACES = PHASE7 / "traces"
SCHEMA_VERSION = 1
