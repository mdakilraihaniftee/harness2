# 04 — Slurm / HPC guide (Phase I)

> **Status: NOT_TESTED on a real Slurm cluster.** This workstation has no Slurm. What *is*
> verified:
> - the allocation→GPU mapping logic, through unit tests with mocked `SLURM_JOB_GPUS`,
>   `SLURM_STEP_GPUS`, `CUDA_VISIBLE_DEVICES` and cgroup-restricted NVML;
> - the `sbatch` argument builder (node vs GPU controls, validation, export encoding), through
>   unit tests and `--dry-run`;
> - script syntax (`bash -n`).
>
> The single-node templates call exactly the scripts that ran on this workstation. The
> multi-node and GH200 paths are untested end to end.

## Files

| file | purpose |
|---|---|
| `scripts/slurm/submit_job.sh` | builds `sbatch` arguments: `--partition --account --qos --constraint --nodelist --exclude --nodes --gpus-per-node [--gpu-type] --cpus-per-task --mem --time --job-gpu-ids --model --model-dir --venv --run …` (`--dry-run` prints only) |
| `qwen_single_gpu.sbatch` | 1 node × 1 GPU: server + gateway + workload |
| `qwen_multi_gpu.sbatch` | 1 node × N GPUs: one replica per GPU (default) or `H2Q_TP=2/4` tensor-parallel replicas |
| `qwen_a100_multinode.sbatch` | N nodes: `H2Q_MULTINODE_MODE=replicas` (independent replicas per node, one gateway) or `pipeline` (one model over nodes with vLLM + Ray started **inside** the allocation) |
| `qwen_gh200.sbatch` | single GH200 (checks aarch64 + Hopper; needs an aarch64 serving env) |
| `harness2_job.sbatch` | server + resumable research workload, `--requeue` |
| `monitor_job.sh JOBID` | `squeue`/`sacct` + log tail (`--follow`) |
| `_job_common.sh` | per-job state dir, job-private GPU lock dir, cleanup trap, workload dispatch |

**Workloads** (`--run` / `H2Q_RUN`): `smoke`, `gate`, `cite`, `pave`, `demo`, `bench`, `serve`.

## Node controls vs GPU controls

- **Nodes** use Slurm's own mechanisms: `--nodelist a100-[01-02]`, `--exclude a100-07`,
  `--nodes 2`, `--partition …`, `--constraint …`. The builder rejects numeric "node names", so a
  GPU index can't be passed where a node name belongs.
- **How many GPUs**: `--gpus-per-node 4 [--gpu-type a100]` (GRES). *Which* physical GPUs is
  Slurm's choice.
- **Which allocated GPUs to use**: `--job-gpu-ids 0,2` are **allocation-local** ids, mapped
  inside the job. Commas are encoded as `:` in `--export` and decoded in the job.
- Inside the job, `harness2-gpu` authorizes only the job/step GPUs. Even a GPU that looks idle
  on the node is never used if it isn't in the allocation (unit-tested).
- The templates pass `--allow-shared --max-gpu-util 100` because GPUs inside an exclusive
  allocation are already yours. On clusters that share GPUs between jobs (`OverSubscribe`,
  MPS), drop those flags.

## Lifecycle and safety

- `#SBATCH --signal=B:TERM@300`: the batch shell gets SIGTERM 5 minutes before the time limit.
  The trap stops **this job's** gateways and servers (the per-job `H2Q_STATE_DIR` means
  `stop --all` can only see this job's servers), and the research queue checkpoints. A requeued
  or resubmitted job with the same `--job-name` resumes and skips finished samples.
- Servers run inside the job's cgroup, so Slurm reclaims them when the job ends. A model server
  never outlives its allocation.
- **Multi-node replicas.** Each node runs one *long-lived* `srun --overlap` step that starts its
  replicas, bound to the node's private address (`--allow-private-bind`, which refuses public
  IPs), and stops them on SIGTERM. The head node runs the only gateway and the agents.
  `LOCAL_QWEN_ALLOWED_HOSTS` is set to the nodes' private IPs.
- **Pipeline mode** starts a Ray head and workers with `srun` inside the allocation only. No
  cluster-wide Ray is used. It's only for models that don't fit on one node; every catalog
  model fits on one node, so replicas is the default.
- Don't mix A100 and GH200 (or 40/80 GB) in one model-parallel group. Submit with
  `--constraint` / `--gpu-type` so all nodes match.
- Weights (`H2Q_MODEL_DIR`) and the serving venv (`H2Q_VENV`) must be on storage the compute
  nodes can see. Download once, on a login or transfer node:
  `H2Q_MODEL_DIR=/proj/…/models scripts/local_qwen/download_model.sh --model qwen3-coder-30b-a3b-fp8 --yes`.
  Logs and state default to node-local `$SLURM_TMPDIR`; multi-node needs a shared
  `H2Q_STATE_DIR`.

## GH200 notes

The Grace CPU is aarch64, so build the serving env **on a GH200 node**. The x86_64 wheels used
here will not run there, and the pinned ripgrep in `setup_environment.sh` is x86_64-only (the
script says so). HBM size (96 or 144 GB variants) and the unified CPU-GPU memory are discovered
through NVML at run time, never assumed. Hopper has native FP8, so the same pinned FP8 model is
the default, keeping results comparable with L40S runs; the extra HBM goes to KV
(`--max-num-seqs 16`, 64K context by default). Do not rely on unified-memory oversubscription:
the scheduler budgets HBM only.

## Recommended defaults

L40S values are measured. A100 and GH200 values are **estimates**, to be re-measured with
`H2Q_RUN=bench`.

| hardware | model | layout |
|---|---|---|
| L40S 48 GB (measured) | 30B-A3B FP8 | 1 GPU per replica, 32K × 4 seqs (shared host) or × 8 seqs (dedicated); replicas for throughput, TP=2 on a PIX pair for lowest latency / most headroom |
| A100 80 GB | 30B-A3B FP8 (weight-only FP8 on Ampere, NOT_TESTED) or BF16 | 1 GPU per replica, `--memory-mode fill`, 32K × 8–16 seqs; one replica per allocated GPU |
| A100 40 GB | 30B-A3B FP8 | TP=2 per replica (weights alone are 29 GiB) |
| GH200 | 30B-A3B FP8 | 1 replica, 64K × 16 seqs |
