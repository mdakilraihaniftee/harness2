#!/usr/bin/env bash
# Read-only audit of processes, GPU state and model routes that could incur hosted-API charges.
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 [--provider-usage]
Read-only. Lists YOUR processes that are agent/inference services or hold hosted-provider
credential variables (names only, never values), GPU processes, Slurm jobs (if Slurm exists),
and classifies every configured model route. Never signals a process; makes no inference call.
  --provider-usage  also read OpenRouter key usage through its read-only /api/v1/key endpoint
USAGE
exit 0; fi
echo "== processes (this user) that are services or hold credential env vars"; h2q audit processes
echo; echo "== GPU compute processes"; nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory --format=csv 2>/dev/null || echo "nvidia-smi unavailable"
if command -v squeue >/dev/null; then echo; echo "== Slurm jobs"; squeue -u "$USER"; fi
echo; echo "== configured model routes"; h2q audit routes
if [[ "${1:-}" == "--provider-usage" ]]; then echo; echo "== local gateway events + OpenRouter read-only usage"; h2q audit verify --openrouter-usage || true; fi
