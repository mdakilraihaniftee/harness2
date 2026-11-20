#!/usr/bin/env bash
# Bounded throughput/latency benchmark against a server (direct) or gateway (replicas).
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 --label TEXT [--server NAME | --gateway NAME --model SERVED] [--concurrency 1,4,8] [--max-tokens 256]
Appends one JSON line per run to research_pilots/phase7/results/throughput.jsonl.
USAGE
exit 0; fi
args=(); while [[ $# -gt 0 ]]; do case "$1" in --gateway) args+=(--unix-socket "$(gw_dir "$2")/gateway.sock"); shift 2;; *) args+=("$1"); shift;; esac; done
h2q bench --out "$H2Q_REPO/research_pilots/phase7/results/throughput.jsonl" "${args[@]}"
