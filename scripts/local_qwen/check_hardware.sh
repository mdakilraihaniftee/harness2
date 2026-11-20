#!/usr/bin/env bash
# Report hardware/software readiness for local Qwen serving. Read-only.
source "$(dirname "$0")/common.sh"
if want_help "$@"; then echo "Usage: $0   (no options) - driver/CUDA, GPUs, topology, Slurm, disk, bwrap, env"; exit 0; fi
echo "host=$(hostname) arch=$(uname -m) cpus=$(nproc) mem=$(free -g | awk '/Mem/{print $2}')G"
command -v nvidia-smi >/dev/null || die "nvidia-smi not found: no NVIDIA driver on this node"
nvidia-smi --query-gpu=index,uuid,name,memory.total,driver_version --format=csv
nvidia-smi topo -m 2>/dev/null | head -12 || true
if nvidia-smi -q 2>/dev/null | grep -q "GH200\|Grace"; then echo "NOTE: Grace-Hopper (GH200) detected: use scripts/slurm/qwen_gh200.sbatch and an aarch64 serving env"; fi
[[ -n "${SLURM_JOB_ID:-}" ]] && echo "Slurm job $SLURM_JOB_ID nodes=${SLURM_JOB_NODELIST:-} job_gpus=${SLURM_JOB_GPUS:-} CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-}"
command -v sbatch >/dev/null && echo "Slurm: available" || echo "Slurm: not installed on this host"
command -v bwrap >/dev/null && bwrap --unshare-all --ro-bind / / true && echo "bubblewrap: OK (network-less agent sandbox available)" || echo "bubblewrap: MISSING/blocked -> local-only agent sandbox unavailable"
df -h "$(dirname "$H2Q_ROOT")" 2>/dev/null | tail -1
[[ -x "$H2Q_VENV/bin/vllm" ]] && "$H2Q_VENV/bin/python" -c "import vllm,torch;print('vllm',vllm.__version__,'torch',torch.__version__,'cuda',torch.version.cuda)" 2>/dev/null | tail -1 || echo "serving env missing: run setup_environment.sh"
[[ -x "$H2Q_REPO/dependencies/tools/bin/rg" ]] && echo "ripgrep: OK" || echo "ripgrep: missing (setup_environment.sh)"
h2q gpu-status --util-samples 1
