#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
"$MATEH_PY" -m research_pilots.mateh.control monitor "$@"
"$MATEH_REPO/scripts/local_qwen/monitor.sh"
