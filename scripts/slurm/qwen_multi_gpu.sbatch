#!/usr/bin/env bash
#SBATCH --job-name=h2q-qwen-multigpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --gpus-per-node=2
#SBATCH --signal=B:TERM@300
# One node, several allocated GPUs (2/4/6 x A100 ...). Default: one independent replica per GPU
# behind one gateway (best throughput when the model fits one GPU). Set H2Q_TP=2 (or 4) for
# tensor parallel replicas instead, e.g. for the BF16 model on 40 GB cards.
source "${H2Q_REPO:-$SLURM_SUBMIT_DIR}/scripts/slurm/_job_common.sh"
n_gpus=$(echo "${CUDA_VISIBLE_DEVICES:-0}" | tr ',' '\n' | grep -c .)
tp="${H2Q_TP:-1}"; replicas="${H2Q_REPLICAS_PER_NODE:-$(( n_gpus / tp ))}"
(( replicas >= 1 )) || { echo "allocation has $n_gpus GPU(s); TP=$tp does not fit"; exit 2; }
echo "allocated GPUs=$n_gpus -> replicas=$replicas x TP=$tp"
export H2Q_GATEWAY_MAX_REQUESTS=$(( replicas * ${H2Q_MAX_NUM_SEQS:-8} ))
"$REPO/scripts/local_qwen/start_server.sh" --name "j$SLURM_JOB_ID" --model "$H2Q_MODEL" "${GPU_ARGS[@]}" \
   --replicas "$replicas" $([[ $tp -gt 1 ]] && echo --tp "$tp") --max-gpus-per-replica "$tp" \
   --max-model-len "${H2Q_MAX_MODEL_LEN:-32768}" --max-num-seqs "${H2Q_MAX_NUM_SEQS:-8}" \
   --allow-shared --max-gpu-util 100 --load-timeout 1800
run_workload "j$SLURM_JOB_ID"
