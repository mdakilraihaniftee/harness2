#!/usr/bin/env bash
# PAVE composer replay (clean / systematic / diagnostic evidence) with the local model.
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 [--name GATEWAY] [--prefix ID] [--samples N] [--chain | --conditions PAVE_P0_K3,PAVE_P2_K3,PAVE_P3_K3]
          [--pave-steps 7] [--experiment-id ...] [--profile local_qwen]
--chain  pre-registered Phase 6/7 chain: CITE_V1 gate first; PAVE only if that sample's gate is valid.
Default: the listed PAVE conditions directly (requires a prior VALID gate for this model).
Resumable with the same --prefix.
USAGE
exit 0; fi
NAME=qwen; PREFIX="pave-$(date +%Y%m%d)"; N=1; CONDS="PAVE_P0_K3,PAVE_P2_K3,PAVE_P3_K3"; CHAIN=0; extra=()
while [[ $# -gt 0 ]]; do case "$1" in --name) NAME="$2"; shift 2;; --prefix) PREFIX="$2"; shift 2;;
  --samples) N="$2"; shift 2;; --conditions) CONDS="$2"; shift 2;; --chain) CHAIN=1; shift;;
  *) extra+=("$1"); shift;; esac; done
sock="$(gw_dir "$NAME")/gateway.sock"; [[ -S "$sock" ]] || die "gateway $NAME not running"
if [[ $CHAIN == 1 ]]; then live=("${extra[@]}"); else live=(--conditions "$CONDS" "${extra[@]}"); fi
cd "$H2Q_REPO" && "$H2Q_PY" -m research_pilots.phase7.batch --prefix "$PREFIX" --samples "$N" --gateway-socket "$sock" -- "${live[@]}" < /dev/null
