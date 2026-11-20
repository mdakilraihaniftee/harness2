#!/usr/bin/env bash
# Run Harness² with every LLM role on the local Qwen (local-only mode).
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage:
  $0 demo [--k 1] [--tasks ledger-1,ledger-2] [--profile local_qwen]   # one complete Harness² task:
       base rollouts, INV/DOM proposals, composition, selection, reflection; all LLM calls local,
       sandboxed; deterministic executor with an exact hidden check
  $0 deterministic                                                    # harness2-demo (no model)
  $0 sweep --bench lab --subset ... [harness2 options]                # benchmark sweep, local-only
       (official judges are refused in local-only mode; --experimental-local-judge is labelled
        EXPERIMENTAL_LOCAL_JUDGE and is not an official score; benchmark rollouts: NOT_TESTED)
Gateway: --name NAME (default qwen) selects \$H2Q_STATE_DIR/gateways/NAME.
USAGE
exit 0; fi
NAME=qwen; mode="${1:-demo}"; shift || true; args=()
while [[ $# -gt 0 ]]; do case "$1" in --name) NAME="$2"; shift 2;; *) args+=("$1"); shift;; esac; done
sock="$(gw_dir "$NAME")/gateway.sock"
case "$mode" in
  deterministic) cd "$H2Q_REPO" && "$H2Q_PY" -m harness2.cli.demo "${args[@]}";;
  demo) [[ -S "$sock" ]] || die "gateway $NAME not running"
        cd "$H2Q_REPO" && "$H2Q_PY" -m harness2.local.demo_live --gateway-socket "$sock" --gateway-events "$(dirname "$sock")/events.jsonl" "${args[@]}" < /dev/null;;
  sweep) srv=$(h2q status --json | "$H2Q_PY" -c "import json,sys;n=sys.argv[1];r=[x for x in json.load(sys.stdin) if x['healthy'] and (x['name']==n or x['name'].startswith(n+'-'))];print(r[0]['name'] if r else '')" "$NAME")
        [[ -n "$srv" ]] || die "no healthy server $NAME"
        eval "$(h2q env --name "$srv" --with-key)"; export HARNESS2_LOCAL_ONLY=1 HARNESS2_LOCAL_GATEWAY_SOCKET="$sock"
        cd "$H2Q_REPO" && "$H2Q_PY" -m harness2.cli.run_sweep --model-profile "${H2Q_PROFILE:-local_qwen}" --local-only "${args[@]}" < /dev/null;;
  *) die "unknown mode $mode (demo|deterministic|sweep)";;
esac
