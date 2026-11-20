#!/usr/bin/env bash
# Level-2 smoke test (tool calls, continuation, streaming, context limits) + OpenCode sandbox check.
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 [--name qwen] [--skip-opencode]
1) direct server smoke test, 2) the same through the gateway socket, 3) OpenCode in the
network-less sandbox repairs a file using the local model (also probes that hosted APIs, the
host's loopback services and the internet are unreachable from the sandbox).
Reports: research_pilots/phase7/results/smoke_*.json, opencode_local_check.json
USAGE
exit 0; fi
NAME=qwen; OC=1
while [[ $# -gt 0 ]]; do case "$1" in --name) NAME="$2"; shift 2;; --skip-opencode) OC=0; shift;; *) die "unknown option $1";; esac; done
srv=$(h2q status --json | "$H2Q_PY" -c "import json,sys;n=sys.argv[1];r=[x for x in json.load(sys.stdin) if x['healthy'] and (x['name']==n or x['name'].startswith(n+'-'))];print(r[0]['name'] if r else '')" "$NAME")
[[ -n "$srv" ]] || die "no healthy server named $NAME* (start_server.sh)"
model=$(h2q status --name "$srv" --json | "$H2Q_PY" -c "import json,sys;print(json.load(sys.stdin)[0]['served_name'])")
R="$H2Q_REPO/research_pilots/phase7/results"; sock="$(gw_dir "$NAME")/gateway.sock"
h2q smoke --server "$srv" --report "$R/smoke_direct_${srv}.json"
[[ -S "$sock" ]] && h2q smoke --unix-socket "$sock" --model "$model" --report "$R/smoke_gateway_${NAME}.json"
if [[ $OC == 1 ]]; then
  (cd "$H2Q_REPO" && "$H2Q_PY" -m research_pilots.phase7.opencode_local_check --gateway-socket "$sock" \
     --gateway-events "$(gw_dir "$NAME")/events.jsonl" --profile "${H2Q_PROFILE:-local_qwen}" < /dev/null)
fi
