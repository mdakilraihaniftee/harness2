"""Self-hosted (local) Qwen inference, cooperative GPU scheduling and local-only routing.

Nothing in this package starts a model or touches a GPU at import time.  The vLLM server runs
in its own environment (scripts/local_qwen/setup_environment.sh); this package only needs the
standard library, plus ``nvidia-ml-py`` when available (``nvidia-smi`` is the fallback).
"""
