#!/usr/bin/env bash
# CITE composer replay on frozen contexts with the local model (resumable, multi-sample).
source "$(dirname "$0")/common.sh"
if want_help "$@"; then cat <<USAGE
Usage: $0 [--name GATEWAY] [--prefix ID] [--samples N] [--conditions CITE_V0,CITE_V1,CITE_V2]
          [--gate-steps 12] [--experiment-id phase7-local-composer] [--profile local_qwen] [--gate]
--gate   run the CITE_V1 composer gate (then the PAVE chain if valid) instead of a CITE replay.
Without --gate, a VALID gate for the same model fingerprint must already exist.
Rerunning with the same --prefix resumes: finished samples are skipped.
USAGE
exit 0; fi
NAME=qwen; PREFIX="cite-$(date +%Y%m%d)"; N=1; CONDS="CITE_V0,CITE_V1,CITE_V2"; GATE=0; extra=()
while [[ $# -gt 0 ]]; do case "$1" in --name) NAME="$2"; shift 2;; --prefix) PREFIX="$2"; shift 2;;
  --samples) N="$2"; shift 2;; --conditions) CONDS="$2"; shift 2;; --gate) GATE=1; shift;;
  *) extra+=("$1"); shift;; esac; done
sock="$(gw_dir "$NAME")/gateway.sock"; [[ -S "$sock" ]] || die "gateway $NAME not running (start_server.sh --name $NAME)"
if [[ $GATE == 1 ]]; then live=(--gate-only "${extra[@]}"); else live=(--conditions "$CONDS" "${extra[@]}"); fi
cd "$H2Q_REPO" && "$H2Q_PY" -m research_pilots.phase7.batch --prefix "$PREFIX" --samples "$N" --gateway-socket "$sock" -- "${live[@]}" < /dev/null
