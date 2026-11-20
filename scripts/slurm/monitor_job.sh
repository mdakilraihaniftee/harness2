#!/usr/bin/env bash
# Monitor a Harness² Slurm job: state, allocation, and the tail of its logs.
set -euo pipefail
if [[ "${1:-}" == "-h" || "${1:-}" == "--help" || -z "${1:-}" ]]; then echo "Usage: $0 JOBID [--log-dir slurm-logs] [--follow]"; exit 0; fi
JOB="$1"; shift; LOG=slurm-logs; FOLLOW=0
while [[ $# -gt 0 ]]; do case "$1" in --log-dir) LOG="$2"; shift 2;; --follow) FOLLOW=1; shift;; *) echo "unknown $1"; exit 2;; esac; done
command -v squeue >/dev/null || { echo "Slurm not available on this host"; exit 2; }
squeue -j "$JOB" -o "%.10i %.20j %.8T %.10M %.6D %R %b" || true
sacct -j "$JOB" --format=JobID,JobName%20,State,Elapsed,NodeList%30,AllocTRES%50 -P | column -t -s'|' || true
f=$(ls -t "$LOG"/*-"$JOB".out 2>/dev/null | head -1 || true)
[[ -n "$f" ]] && { if [[ $FOLLOW == 1 ]]; then tail -f "$f"; else tail -40 "$f"; fi; } || echo "no log yet in $LOG"
