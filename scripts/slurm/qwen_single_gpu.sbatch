#!/usr/bin/env bash
#SBATCH --job-name=h2q-qwen-1gpu
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --gpus-per-node=1
#SBATCH --signal=B:TERM@300
# Single-node, single-GPU Qwen server + workload (H2Q_RUN=smoke|gate|cite|pave|demo|bench|serve).
# Partition/account/time/nodes are given at submission (scripts/slurm/submit_job.sh); none are
# hard-coded. Only the job's allocated GPU is visible/used (allocation-local id 0).
source "${H2Q_REPO:-$SLURM_SUBMIT_DIR}/scripts/slurm/_job_common.sh"
"$REPO/scripts/local_qwen/check_hardware.sh" | tail -8
"$REPO/scripts/local_qwen/start_server.sh" --name "j$SLURM_JOB_ID" --model "$H2Q_MODEL" "${GPU_ARGS[@]}" \
   --max-model-len "${H2Q_MAX_MODEL_LEN:-32768}" --max-num-seqs "${H2Q_MAX_NUM_SEQS:-4}" \
   --allow-shared --max-gpu-util 100 --load-timeout 1800
run_workload "j$SLURM_JOB_ID"
