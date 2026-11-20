#!/usr/bin/env bash
#SBATCH --job-name=h2q-harness2
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --gpus-per-node=1
#SBATCH --signal=B:TERM@300
#SBATCH --requeue
# Server + resumable Harness² research workload in one allocation. The workload queue lives in
# research_pilots/phase7/results/queues/slurm-<job-name>-*.json, so a requeued/resubmitted job
# with the same --job-name skips completed samples.
source "${H2Q_REPO:-$SLURM_SUBMIT_DIR}/scripts/slurm/_job_common.sh"
"$REPO/scripts/local_qwen/start_server.sh" --name "j$SLURM_JOB_ID" --model "$H2Q_MODEL" "${GPU_ARGS[@]}" \
   --max-num-seqs "${H2Q_MAX_NUM_SEQS:-4}" --allow-shared --max-gpu-util 100 --load-timeout 1800
H2Q_RUN="${H2Q_RUN:-gate}" run_workload "j$SLURM_JOB_ID"
