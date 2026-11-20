#!/usr/bin/env bash
# Block until a Harness²-launched server is healthy (or fail with its failure category).
source "$(dirname "$0")/common.sh"
if want_help "$@"; then echo "Usage: $0 [--name qwen] [--timeout 1200]"; exit 0; fi
h2q wait "$@"
