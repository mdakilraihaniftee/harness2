#!/usr/bin/env bash
# Evidence that no paid provider endpoint was contacted (gateway accounting + read-only usage).
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 [--since UNIX_TIME] [--expect-models a,b] [--openrouter-usage]
Summarises every Harness² gateway event log: all requests must name an expected local model with
cost 0. Combined with the sandbox (agents have no network except the gateway socket) this is the
runtime evidence; --openrouter-usage additionally reads the OpenRouter key's usage counters through
the read-only /api/v1/key endpoint (compare with docs/local_qwen/00_cost_and_process_audit.md).
USAGE
exit 0; fi
h2q audit verify "$@"
