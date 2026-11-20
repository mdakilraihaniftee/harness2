#!/usr/bin/env bash
# One-shot (or --watch N) view of servers, gateways, GPUs, queues and recent gateway traffic.
source "$(dirname "$0")/common.sh"
if want_help "$@"; then echo "Usage: $0 [--watch SECONDS]"; exit 0; fi
show() {
  date; h2q status
  for d in "$H2Q_STATE_DIR"/gateways/*/; do [[ -d "$d" ]] || continue; n=$(basename "$d")
    if gw_owned_alive "$n"; then curl -s --unix-socket "$d/gateway.sock" http://x/gateway/stats | "$H2Q_PY" -c "import json,sys;d=json.load(sys.stdin);print('gateway',sys.argv[1],d['counts'],[(u['name'],u['healthy'],u['inflight']) for u in d['upstreams']])" "$n"; fi; done
  nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu --format=csv,noheader
  for q in "$H2Q_REPO"/research_pilots/phase7/results/queues/*.json; do [[ -f "$q" ]] && "$H2Q_PY" -c "import json,sys,collections;d=json.load(open(sys.argv[1]));print('queue',sys.argv[1].split('/')[-1],dict(collections.Counter(t['status'] for t in d['tasks'].values())))" "$q"; done
}
if [[ "${1:-}" == "--watch" ]]; then while true; do clear; show; sleep "${2:-10}"; done; else show; fi
