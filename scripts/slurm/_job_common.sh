# Sourced by the *.sbatch scripts. Per-job state so cleanup can never touch other jobs' servers.
set -euo pipefail
REPO="${H2Q_REPO:-${SLURM_SUBMIT_DIR:-$(pwd)}}"
[[ -f "$REPO/scripts/local_qwen/common.sh" ]] || { echo "run sbatch from the repository root (or set H2Q_REPO)"; exit 2; }
# Node-local scratch for logs/state unless a shared dir is required (multi-node sets it).
export H2Q_ROOT="${H2Q_ROOT:-${SLURM_TMPDIR:-${TMPDIR:-/tmp}}/${USER}-h2q-${SLURM_JOB_ID}}"
export H2Q_STATE_DIR="${H2Q_STATE_DIR:-${H2Q_ROOT}/state}"
export H2Q_LOG_DIR="${H2Q_LOG_DIR:-${H2Q_ROOT}/logs}"
# Weights + serving env must be on storage visible to the compute node (set by the user).
: "${H2Q_MODEL_DIR:?set H2Q_MODEL_DIR to a shared directory with the verified weights}"
: "${H2Q_VENV:?set H2Q_VENV to the serving venv for this node architecture}"
export HARNESS2_GPU_LOCK_DIR="${H2Q_STATE_DIR}/gpu-locks"   # job-private advisory locks
mkdir -p "$H2Q_STATE_DIR" "$H2Q_LOG_DIR"
source "$REPO/scripts/local_qwen/common.sh"
JOB_GPUS="${H2Q_JOB_GPU_IDS:-}"; JOB_GPUS="${JOB_GPUS//:/,}"   # allocation-LOCAL ids
GPU_ARGS=(); [[ -n "$JOB_GPUS" ]] && GPU_ARGS=(--gpus "$JOB_GPUS")
echo "job=$SLURM_JOB_ID nodes=${SLURM_JOB_NODELIST:-} host=$(hostname) job_gpus=${SLURM_JOB_GPUS:-${SLURM_STEP_GPUS:-}} CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-} state=$H2Q_STATE_DIR"
cleanup() {
  local rc=$?
  echo "[cleanup] stopping this job's gateways/servers (rc=$rc)"
  "$REPO/scripts/local_qwen/stop_server.sh" --all || true
  exit $rc
}
trap cleanup EXIT
trap 'echo "[signal] SIGTERM: checkpointing and shutting down"; exit 143' TERM INT
run_workload() {  # $1 gateway name
  local gw="$1"
  case "${H2Q_RUN:-smoke}" in
    smoke) "$REPO/scripts/local_qwen/run_smoke_test.sh" --name "$gw";;
    gate)  "$REPO/scripts/local_qwen/run_cite.sh" --name "$gw" --gate --prefix "slurm-${SLURM_JOB_NAME}-gate" --samples "${H2Q_SAMPLES:-5}";;
    cite)  "$REPO/scripts/local_qwen/run_cite.sh" --name "$gw" --prefix "slurm-${SLURM_JOB_NAME}-cite" --samples "${H2Q_SAMPLES:-5}";;
    pave)  "$REPO/scripts/local_qwen/run_pave.sh" --name "$gw" --prefix "slurm-${SLURM_JOB_NAME}-pave" --samples "${H2Q_SAMPLES:-5}";;
    demo)  "$REPO/scripts/local_qwen/run_harness2.sh" demo --name "$gw";;
    bench) "$REPO/scripts/local_qwen/benchmark_throughput.sh" --gateway "$gw" --model "$("$H2Q_PY" -c "from harness2.local import catalog;print(catalog.get('$H2Q_MODEL').served_name)")" --label "slurm-$SLURM_JOB_ID $(hostname)" --concurrency 1,4,8,16;;
    serve) echo "serving until the time limit (gateway socket $(gw_dir "$gw")/gateway.sock)"; while true; do sleep 60 & wait $!; done;;
    *) echo "unknown H2Q_RUN=${H2Q_RUN}"; exit 2;;
  esac
}
