#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
exec "$MATEH_PY" -m research_pilots.mateh.collect --experiment-id smoke-v1 --limit 1 --seeds 17 "$@"
