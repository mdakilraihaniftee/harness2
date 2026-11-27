#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
exec "$MATEH_PY" -m research_pilots.mateh.collect --resume --retry-failed "$@"
