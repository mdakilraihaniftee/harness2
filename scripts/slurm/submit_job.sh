#!/usr/bin/env bash
# Build and submit an sbatch command. Node controls (--nodelist/--exclude/--nodes/--partition)
# and GPU controls (--gpus-per-node, --job-gpu-ids) are separate; nothing site-specific is assumed.
source "$(dirname "$0")/../local_qwen/common.sh"
h2q slurm-submit "$@"
