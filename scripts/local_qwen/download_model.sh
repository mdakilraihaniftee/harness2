#!/usr/bin/env bash
# Download ONE catalog model at its pinned revision and verify every file's SHA-256 against the
# Hugging Face LFS metadata. Never runs implicitly: you must name the model and pass --yes.
source "$(dirname "$0")/common.sh"
usage() { cat <<USAGE
Usage: $0 --model KEY --yes [--dest DIR] [--dry-run] [--verify-only]
  --model KEY    catalog key (see: scripts/local_qwen/gpu_status.sh --models)
  --dest DIR     target directory (default: \$H2Q_MODEL_DIR/KEY = ${H2Q_MODEL_DIR}/KEY)
  --yes          confirm the storage/network use (sizes are printed by --dry-run)
  --verify-only  only re-verify checksums of an existing download
Requires the serving env (setup_environment.sh) for the 'hf' downloader. Public weights only;
no token is sent unless HF_TOKEN is already set in your shell.
USAGE
}
want_help "$@" && { usage; exit 0; }
MODEL=""; DEST=""; YES=0; DRY=0; VERIFY_ONLY=0
while [[ $# -gt 0 ]]; do case "$1" in
  --model) MODEL="$2"; shift 2;; --dest) DEST="$2"; shift 2;; --yes) YES=1; shift;;
  --dry-run) DRY=1; shift;; --verify-only) VERIFY_ONLY=1; shift;; *) die "unknown option $1";; esac; done
[[ -n "$MODEL" ]] || { usage; die "--model is required"; }
eval "$(h2q model-info --model "$MODEL" --shell)"   # sets REPO REVISION WEIGHT_GB
DEST="${DEST:-${H2Q_MODEL_DIR}/${MODEL}}"
echo "model=$MODEL repo=$REPO revision=$REVISION weights=${WEIGHT_GB}GB dest=$DEST"
probe="$DEST"; while [[ ! -d "$probe" ]]; do probe="$(dirname "$probe")"; done
avail=$(df -BG --output=avail "$probe" | tail -1 | tr -dc 0-9)
echo "free space at destination: ${avail}G"
[[ $DRY == 1 ]] && exit 0
[[ -x "$H2Q_VENV/bin/hf" ]] || die "serving env missing: run setup_environment.sh"
if [[ $VERIFY_ONLY == 0 ]]; then
  [[ $YES == 1 ]] || die "refusing to download ${WEIGHT_GB} GB without --yes"
  (( avail > ${WEIGHT_GB%.*} + 5 )) || die "insufficient space at $DEST"
  mkdir -p "$DEST"
  HF_HUB_DISABLE_TELEMETRY=1 "$H2Q_VENV/bin/hf" download "$REPO" --revision "$REVISION" --local-dir "$DEST"
fi
"$H2Q_VENV/bin/python" -I "$H2Q_REPO/harness2/local/verify_download.py" "$REPO" "$REVISION" "$DEST"
