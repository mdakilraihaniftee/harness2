#!/usr/bin/env bash
# Select GPUs, start vLLM server(s) and the local-only gateway in front of them.
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 [--name NAME] [harness2-qwen serve options...]
Starts server NAME (or NAME-0..N-1 with --replicas N) and gateway NAME (socket
\$H2Q_STATE_DIR/gateways/NAME/gateway.sock). All selection options are passed through, e.g.:
  $0 --gpus 0,2,3 --exclude-gpus 1            # never GPU 1
  $0 --mode auto --wait --poll-seconds 30 --timeout-seconds 1800
  $0 --replicas 3 --gpus 0,2,3                # three independent replicas
  $0 --mode manual --gpus 2,3 --tp 2          # tensor parallel on an exact pair
  $0 --model qwen2.5-coder-7b-instruct --name qwen7b --port 8100
  $0 --dry-run ...                            # print placement + vLLM command only
Env: H2Q_MODEL H2Q_MODEL_DIR H2Q_VENV H2Q_EXCLUDE_GPUS H2Q_GATEWAY_TCP_PORT H2Q_GATEWAY_MAX_REQUESTS
Full option list:
USAGE
(cd "$H2Q_REPO" && "$H2Q_PY" -m harness2.local.cli serve --help | sed -n '/^options/,$p'); exit 0; fi
NAME=qwen; REPLICAS=1; DRY=0; args=()
while [[ $# -gt 0 ]]; do case "$1" in
  --name) NAME="$2"; shift 2;; --replicas) REPLICAS="$2"; args+=("$1" "$2"); shift 2;;
  --dry-run) DRY=1; args+=("$1"); shift;; *) args+=("$1"); shift;; esac; done
mkdir -p "$H2Q_LOG_DIR" "$H2Q_STATE_DIR"
model_dir="${H2Q_MODEL_DIR}/${H2Q_MODEL}"; has_model=0; for a in "${args[@]}"; do [[ "$a" == "--model" ]] && has_model=1; done
[[ $has_model == 0 ]] && args=(--model "$H2Q_MODEL" "${args[@]}")
h2q serve --name "$NAME" --venv "$H2Q_VENV" --log-dir "$H2Q_LOG_DIR" --wait-ready "${args[@]}"
[[ $DRY == 1 ]] && exit 0
if [[ "$REPLICAS" -gt 1 ]]; then servers=(); for i in $(seq 0 $((REPLICAS-1))); do servers+=("$NAME-$i"); done; else servers=("$NAME"); fi
if [[ "${H2Q_NO_GATEWAY:-0}" == 1 ]]; then echo "servers started (H2Q_NO_GATEWAY=1: no gateway)"; exit 0; fi
start_gateway "$NAME" "${servers[@]}"
echo "export HARNESS2_LOCAL_GATEWAY_SOCKET=$(gw_dir "$NAME")/gateway.sock"
