#!/usr/bin/env bash
#SBATCH --job-name=h2q-qwen-multinode
#SBATCH --nodes=2
#SBATCH --ntasks-per-node=1
#SBATCH --gpus-per-node=4
#SBATCH --signal=B:TERM@300
# Multi-node, two modes (H2Q_MULTINODE_MODE):
#  replicas (default): every node runs independent replicas on ITS allocated GPUs (srun step per
#      node), bound to the node's private address; the head node runs the gateway and the agents.
#      Use this whenever the model fits on one node (it does for every catalog model).
#  pipeline: ONE model across nodes (vLLM + Ray started inside this allocation only:
#      TP = GPUs per node, PP = nodes). Only for models that do not fit one node. NOT_TESTED here.
# Requires H2Q_STATE_DIR on a filesystem shared by all nodes. Never mixes GPU types: submit with
# --constraint/--gpu-type so all nodes are alike.
export H2Q_STATE_DIR="${H2Q_STATE_DIR:?multi-node needs a SHARED H2Q_STATE_DIR}"
source "${H2Q_REPO:-$SLURM_SUBMIT_DIR}/scripts/slurm/_job_common.sh"
mapfile -t NODES < <(scontrol show hostnames "$SLURM_JOB_NODELIST")
HEAD="${NODES[0]}"; mode="${H2Q_MULTINODE_MODE:-replicas}"
addr_of() { srun --nodes=1 --ntasks=1 -w "$1" --overlap hostname -I | awk '{print $1}'; }
if [[ "$mode" == "replicas" ]]; then
  servers=(); allowed=(); r="${H2Q_REPLICAS_PER_NODE:-1}"
  rm -f "$H2Q_STATE_DIR"/ready-n* 2>/dev/null || true
  for i in "${!NODES[@]}"; do
    n="${NODES[$i]}"; ip="$(addr_of "$n")"; allowed+=("$ip")
    # One LONG-LIVED srun step per node: Slurm confines it to that node's allocated GPUs, and
    # (proctrack/cgroup) would kill the servers if the step exited, so the step stays up and
    # stops its own servers on SIGTERM at job end.
    srun --nodes=1 --ntasks=1 -w "$n" --overlap --kill-on-bad-exit=1 bash -c '
      set -e; trap "\"$0\"/scripts/local_qwen/stop_server.sh --name $1 || true; exit 0" TERM INT
      H2Q_NO_GATEWAY=1 "$0/scripts/local_qwen/start_server.sh" --name "$1" --model "$H2Q_MODEL" \
        --host "$2" --allow-private-bind --replicas "$3" --max-num-seqs "${H2Q_MAX_NUM_SEQS:-8}" \
        --allow-shared --max-gpu-util 100 --load-timeout 1800
      touch "$H2Q_STATE_DIR/ready-n$4"
      while true; do sleep 60 & wait $!; done' "$REPO" "j${SLURM_JOB_ID}-n$i" "$ip" "$r" "$i" &
    if [[ $r -gt 1 ]]; then for k in $(seq 0 $((r-1))); do servers+=("j${SLURM_JOB_ID}-n$i-$k"); done
    else servers+=("j${SLURM_JOB_ID}-n$i"); fi
  done
  for _ in $(seq 1 360); do [[ $(ls "$H2Q_STATE_DIR"/ready-n* 2>/dev/null | wc -l) -ge ${#NODES[@]} ]] && break; sleep 5; done
  [[ $(ls "$H2Q_STATE_DIR"/ready-n* 2>/dev/null | wc -l) -ge ${#NODES[@]} ]] || { echo "not all node servers became ready"; exit 3; }
  export LOCAL_QWEN_ALLOWED_HOSTS="$(IFS=,; echo "${allowed[*]}")"
  start_gateway "j$SLURM_JOB_ID" "${servers[@]}"
  run_workload "j$SLURM_JOB_ID"
else
  echo "pipeline mode: NOT_TESTED on real hardware in this repository"
  port=$((6379 + SLURM_JOB_ID % 1000)); head_ip="$(addr_of "$HEAD")"
  srun --nodes=1 --ntasks=1 -w "$HEAD" --overlap "$H2Q_VENV/bin/ray" start --head --node-ip-address "$head_ip" --port "$port" --block &
  sleep 20
  for n in "${NODES[@]:1}"; do srun --nodes=1 --ntasks=1 -w "$n" --overlap "$H2Q_VENV/bin/ray" start --address "$head_ip:$port" --block & done
  sleep 30
  gpn=$(echo "${CUDA_VISIBLE_DEVICES:-0}" | tr ',' '\n' | grep -c .)
  RAY_ADDRESS="$head_ip:$port" "$REPO/scripts/local_qwen/start_server.sh" --name "j$SLURM_JOB_ID" \
     --model "$H2Q_MODEL" --mode manual --gpus "$(seq -s, 0 $((gpn-1)))" --tp "$gpn" --pp 1 \
     --distributed-backend ray --vllm-arg=--pipeline-parallel-size --vllm-arg="${#NODES[@]}" \
     --allow-shared --max-gpu-util 100 --load-timeout 3600
  run_workload "j$SLURM_JOB_ID"
fi
