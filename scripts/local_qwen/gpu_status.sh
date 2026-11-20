#!/usr/bin/env bash
# GPU inventory + eligibility for a model under a policy (all harness2-gpu status options).
source "$(dirname "$0")/common.sh"
if want_help "$@"; then (cd "$H2Q_REPO" && "$H2Q_PY" -m harness2.local.cli gpu-status --help); echo; echo "Also: $0 --models  (list catalog)"; exit 0; fi
[[ "${1:-}" == "--models" ]] && { h2q models; exit 0; }
h2q gpu-status "$@"
