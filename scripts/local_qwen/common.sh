# Shared defaults for scripts/local_qwen/*.sh and scripts/slurm/*. Source, don't execute.
# Every value can be overridden from the environment; nothing here contains secrets.
set -euo pipefail
H2Q_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# Node-local storage for the vLLM environment and weights. On Slurm, override with
# H2Q_ROOT=$SLURM_TMPDIR/... or a project filesystem; never assume /scratch exists.
H2Q_ROOT="${H2Q_ROOT:-/scratch/${USER}/harness2-qwen}"
H2Q_VENV="${H2Q_VENV:-${H2Q_ROOT}/venv}"
H2Q_MODEL_DIR="${H2Q_MODEL_DIR:-${H2Q_ROOT}/models}"
H2Q_STATE_DIR="${H2Q_STATE_DIR:-${H2Q_ROOT}/state}"
H2Q_LOG_DIR="${H2Q_LOG_DIR:-${H2Q_ROOT}/logs}"
H2Q_MODEL="${H2Q_MODEL:-qwen3-coder-30b-a3b-fp8}"
H2Q_VLLM_VERSION="${H2Q_VLLM_VERSION:-0.33.0}"
H2Q_PY="${H2Q_PY:-${H2Q_REPO}/.venv/bin/python}"
export H2Q_REPO H2Q_ROOT H2Q_VENV H2Q_MODEL_DIR H2Q_STATE_DIR H2Q_LOG_DIR H2Q_MODEL H2Q_VLLM_VERSION H2Q_PY
h2q() { (cd "$H2Q_REPO" && "$H2Q_PY" -m harness2.local.cli "$@"); }
die() { echo "ERROR: $*" >&2; exit 2; }
want_help() { for a in "$@"; do [[ "$a" == "-h" || "$a" == "--help" ]] && return 0; done; return 1; }

# ---- gateway helpers (one gateway per named deployment; Unix socket 0600 + optional loopback TCP)
gw_dir() { echo "${H2Q_STATE_DIR}/gateways/$1"; }
gw_pid() { local f; f="$(gw_dir "$1")/ready.json"; [[ -f "$f" ]] && "$H2Q_PY" -c "import json,sys;print(json.load(open(sys.argv[1]))['pid'])" "$f"; }
gw_owned_alive() {  # $1=name -> 0 if the recorded gateway pid is ours and is a harness2 gateway
  local pid; pid="$(gw_pid "$1")" || return 1; [[ -n "$pid" && -r /proc/$pid/cmdline ]] || return 1
  [[ "$(stat -c %u /proc/$pid)" == "$(id -u)" ]] || return 1
  tr '\0' ' ' < /proc/$pid/cmdline | grep -q "harness2-qwen gateway\|harness2.local.gateway\|local.cli gateway"
}
start_gateway() {  # $1=gateway name, rest: server names
  local name="$1"; shift; local d; d="$(gw_dir "$name")"; mkdir -p "$d"; chmod 700 "$H2Q_STATE_DIR" "$d"
  if gw_owned_alive "$name"; then echo "gateway $name already running (pid $(gw_pid "$name"))"; return 0; fi
  rm -f "$d/ready.json" "$d/gateway.sock"
  # setsid -f: always fork + new session, so the gateway never keeps the caller's pipes/wait alive.
  (cd "$H2Q_REPO" && exec setsid -f "$H2Q_PY" -m harness2.local.cli gateway --servers "$@" \
      --unix-socket "$d/gateway.sock" --events "$d/events.jsonl" --summary "$d/summary.json" \
      --ready-file "$d/ready.json" --max-concurrent-requests "${H2Q_GATEWAY_MAX_REQUESTS:-8}" \
      ${H2Q_GATEWAY_TCP_PORT:+--port "$H2Q_GATEWAY_TCP_PORT"} \
      > "$H2Q_LOG_DIR/gateway-$name.log" 2>&1 < /dev/null)
  for _ in $(seq 1 60); do [[ -f "$d/ready.json" ]] && break; sleep 0.5; done
  [[ -f "$d/ready.json" ]] || die "gateway $name failed to start; see $H2Q_LOG_DIR/gateway-$name.log"
  echo "gateway $name: socket $d/gateway.sock events $d/events.jsonl"
}
stop_gateway() {
  local name="$1"
  if gw_owned_alive "$name"; then kill -TERM "$(gw_pid "$name")"; echo "gateway $name stopped"; else echo "gateway $name not running (nothing signalled)"; fi
}
