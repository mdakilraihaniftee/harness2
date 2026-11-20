#!/usr/bin/env bash
#SBATCH --job-name=h2q-qwen-gh200
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --gpus-per-node=1
#SBATCH --signal=B:TERM@300
# Single GH200 (Grace CPU aarch64 + Hopper GPU). H2Q_VENV must be an aarch64 serving env built
# ON a GH200 node (setup_environment.sh); x86_64 wheels do not run here. HBM size and unified
# memory are discovered at run time (NVML), never assumed. The same pinned FP8 model is the
# default so results stay comparable with the L40S/A100 runs; larger batches use the extra HBM.
source "${H2Q_REPO:-$SLURM_SUBMIT_DIR}/scripts/slurm/_job_common.sh"
[[ "$(uname -m)" == "aarch64" ]] || { echo "not an aarch64 (Grace) node: $(uname -m)"; exit 2; }
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | grep -qi "GH200\|H100\|H200" || { echo "GPU is not Hopper/GH200"; exit 2; }
"$H2Q_VENV/bin/python" -c "import platform,torch,vllm;assert platform.machine()=='aarch64';print('torch',torch.__version__,'cuda',torch.version.cuda,'vllm',vllm.__version__)"
"$REPO/scripts/local_qwen/start_server.sh" --name "j$SLURM_JOB_ID" --model "$H2Q_MODEL" "${GPU_ARGS[@]}" \
   --max-model-len "${H2Q_MAX_MODEL_LEN:-65536}" --max-num-seqs "${H2Q_MAX_NUM_SEQS:-16}" \
   --allow-shared --max-gpu-util 100 --load-timeout 1800
run_workload "j$SLURM_JOB_ID"
