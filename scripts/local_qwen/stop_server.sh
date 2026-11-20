#!/usr/bin/env bash
# Stop servers/gateways that THIS user launched through Harness² (verified ownership only).
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 [--name NAME | --all] [--dry-run]
Stops gateway NAME and servers NAME / NAME-<i>. Ownership is verified (uid, host, boot, PID start
time, vLLM command line, process group) before any signal; other users' processes are never
touched. GPU reservations are released.
USAGE
exit 0; fi
NAME=qwen; ALL=0; DRY=0
while [[ $# -gt 0 ]]; do case "$1" in --name) NAME="$2"; shift 2;; --all) ALL=1; shift;; --dry-run) DRY=1; shift;; *) die "unknown option $1";; esac; done
if [[ $ALL == 1 ]]; then gws=$(ls "$H2Q_STATE_DIR/gateways" 2>/dev/null || true); else gws="$NAME"; fi
for g in $gws; do [[ $DRY == 1 ]] && echo "would stop gateway $g" || stop_gateway "$g"; done
if [[ $DRY == 1 ]]; then h2q status; exit 0; fi
if [[ $ALL == 1 ]]; then h2q stop --all; else
  for s in $(h2q status --json | "$H2Q_PY" -c "import json,sys;n=sys.argv[1];print(' '.join(r['name'] for r in json.load(sys.stdin) if r['alive'] and (r['name']==n or r['name'].startswith(n+'-'))))" "$NAME"); do h2q stop --name "$s"; done
fi
