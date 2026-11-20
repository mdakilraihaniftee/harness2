# Harness² on a self-hosted Qwen (local-only, zero hosted inference)

Default model: **Qwen3-Coder-30B-A3B-Instruct-FP8** @ `dcaee4d4…`, served by **vLLM 0.33.0**
(`--tool-call-parser qwen3_coder`). One L40S per replica (~40 GiB).

- Agents (OpenCode) run in a bubblewrap sandbox with **no network** except a Unix socket to the
  local gateway.
- The gateway forwards only to Harness²-launched local servers, and only for the served model.
- Paid credentials in `.env` are kept but never reach local-only processes.

| doc | content |
|---|---|
| [00](00_cost_and_process_audit.md) | cost and process audit |
| [01](01_hardware_and_model_selection.md) | hardware and model choice |
| [02](02_local_inference_architecture.md) | architecture and local-only guarantees |
| [03](03_gpu_scheduler_design.md) | GPU scheduler |
| [04](04_slurm_cluster_guide.md) | Slurm |
| [05](05_verification_results.md) | verification |
| [06](06_performance_results.md) | performance |
| [07](07_remaining_limitations.md) | limitations |

All commands run from the repository root. Defaults:

| setting | default |
|---|---|
| `H2Q_ROOT` | `/scratch/$USER/harness2-qwen` (venv, weights, logs, state) |
| `H2Q_MODEL` | `qwen3-coder-30b-a3b-fp8` |
| gateway socket | `$H2Q_ROOT/state/gateways/<name>/gateway.sock` |

Every script answers `--help`.

## 0. One-time setup (already done on this workstation)

```bash
scripts/local_qwen/audit_costs.sh                      # read-only: processes, routes, GPU apps
scripts/local_qwen/setup_environment.sh                # vLLM 0.33.0 venv + FlashInfer kernels + pinned ripgrep + nvidia-ml-py
scripts/local_qwen/download_model.sh --model qwen3-coder-30b-a3b-fp8 --dry-run   # shows size/space
scripts/local_qwen/download_model.sh --model qwen3-coder-30b-a3b-fp8 --yes       # pinned revision + per-file SHA-256 verification
scripts/local_qwen/check_hardware.sh
scripts/local_qwen/gpu_status.sh --models               # pinned catalog
```

## 1. Run on one local GPU

```bash
scripts/local_qwen/start_server.sh --gpus 2             # exactly one GPU: 2 (fails if it is not eligible)
export HARNESS2_LOCAL_GATEWAY_SOCKET=$H2Q_ROOT/state/gateways/qwen/gateway.sock   # printed by the script
scripts/local_qwen/run_smoke_test.sh                    # 9 API checks direct + via gateway + OpenCode sandbox check
```

The low-level equivalent, which starts a server only (no gateway):
`.venv/bin/harness2-qwen serve --gpus 2 --wait-ready --port 8000`.

## 2. Automatically select an eligible GPU

```bash
.venv/bin/harness2-gpu status                           # inventory + why each GPU is (not) eligible
.venv/bin/harness2-gpu select --mode auto               # plan only (JSON), no launch
scripts/local_qwen/start_server.sh --mode auto          # 1 GPU, unshared, util <= 50 %, fits with 2 GiB reserve
scripts/local_qwen/start_server.sh --mode auto --min-free-vram-gb 25 --reserve-vram-gb 6 --max-gpu-util 60
```

Auto mode is fragmentation-aware. With GPU 0 busy and GPUs 1–3 idle, it picks **GPU 1**,
GPU 0's PCIe partner, so that the idle 2–3 pair stays free for a TP=2 job. Exclude GPU 1 if
it is off limits (section 3).

## 3. Use GPUs 0, 2, 3 and never GPU 1

```bash
.venv/bin/harness2-gpu select --gpus 0,2,3 --exclude-gpus 1
scripts/local_qwen/start_server.sh --gpus 0,2,3 --exclude-gpus 1
export H2Q_EXCLUDE_GPUS=1                               # or make the exclusion the default for every script
```

Workstation ids are `nvidia-smi` indices. Inside Slurm they are allocation-local. UUIDs
(`GPU-…`) work everywhere.

## 4. Wait for an eligible GPU

```bash
scripts/local_qwen/start_server.sh --mode auto --wait --poll-seconds 30 --timeout-seconds 1800
.venv/bin/harness2-gpu select --gpus 3 --wait --poll-seconds 30 --timeout-seconds 1800   # exit 3 on timeout, 130 on Ctrl-C
```

Nothing is held while waiting.

## 5. Multiple parallel Qwen replicas

```bash
scripts/local_qwen/start_server.sh --name qwen --replicas 3 --gpus 0,2,3 --exclude-gpus 1   # servers qwen-0..2, one gateway "qwen"
H2Q_GATEWAY_MAX_REQUESTS=12 scripts/local_qwen/start_server.sh --name qwen --replicas 2 --max-num-seqs 8
scripts/local_qwen/start_server.sh --name tp --mode manual --gpus 2,3 --tp 2 --max-num-seqs 8   # TP=2 on a same-switch pair
scripts/local_qwen/benchmark_throughput.sh --gateway qwen --model qwen3-coder-30b-a3b-instruct-fp8 --label "3 replicas" --concurrency 4,8,16
```

A second deployment needs its own `--name` and a free `--port` (or `--auto-port`). Port
conflicts are detected before launch (`PORT_CONFLICT`).

## 6. Deterministic demo (no model)

```bash
scripts/local_qwen/run_harness2.sh deterministic        # = harness2-demo
```

## 7. One complete Harness² task with every LLM role on local Qwen

```bash
scripts/local_qwen/run_harness2.sh demo --k 1 --tasks ledger-1
scripts/local_qwen/run_harness2.sh demo --k 2 --tasks ledger-1,ledger-2    # includes a real selector session
```

This runs base rollouts, INV/DOM proposals, probes, composition, selection and reflection. The
report (`runs/local_demo/<fingerprint>/<time>/local_demo_report.json`) contains the hidden exact
check per task.

## 8. PAVE composer replay (frozen contexts, hidden deterministic evaluation)

```bash
scripts/local_qwen/run_pave.sh --chain --prefix pave-prereg --samples 5            # pre-registered: CITE_V1 gate, then P0/P2/P3 (12/7 steps)
scripts/local_qwen/run_pave.sh --prefix pave-relaxed --samples 3 \
    --experiment-id phase7b-relaxed-steps --pave-steps 16                          # direct P0/P2/P3; needs a VALID gate for this experiment id
```

## 9. CITE composer replay

```bash
scripts/local_qwen/run_cite.sh --gate --prefix gate-prereg --samples 5             # CITE_V1 gate, Phase 6 caps
scripts/local_qwen/run_cite.sh --prefix cite-relaxed --samples 3 \
    --experiment-id phase7b-relaxed-steps --gate-steps 24                          # CITE_V0, V1, V2
.venv/bin/python -m research_pilots.phase7.finalize                                # tables -> results/phase7_table.md
```

## 10. One-node A100 Slurm job

```bash
export H2Q_MODEL_DIR=/path/to/shared/models H2Q_VENV=/path/to/x86_64/serving-venv
scripts/slurm/submit_job.sh --template single --partition <PARTITION> --gpus-per-node 1 --gpu-type a100 \
    --time 04:00:00 --cpus-per-task 16 --mem 128G --model qwen3-coder-30b-a3b-fp8 \
    --model-dir "$H2Q_MODEL_DIR" --venv "$H2Q_VENV" --run gate --dry-run   # drop --dry-run to submit
scripts/slurm/submit_job.sh --template multi_gpu --partition <PARTITION> --gpus-per-node 4 --gpu-type a100 \
    --model-dir "$H2Q_MODEL_DIR" --venv "$H2Q_VENV" --run bench            # one replica per allocated GPU
scripts/slurm/submit_job.sh --template single --partition <PARTITION> --nodelist <node> --run smoke --model-dir "$H2Q_MODEL_DIR" --venv "$H2Q_VENV"
scripts/slurm/submit_job.sh --template single --partition <PARTITION> --exclude <bad-node> --job-gpu-ids 0 --run serve --model-dir "$H2Q_MODEL_DIR" --venv "$H2Q_VENV"
```

## 11. Multi-node A100 job

```bash
export H2Q_STATE_DIR=/path/to/shared/h2q-state            # visible to all nodes
scripts/slurm/submit_job.sh --template multinode --nodes 2 --gpus-per-node 4 --gpu-type a100 \
    --partition <PARTITION> --multinode-mode replicas --replicas-per-node 4 \
    --model-dir "$H2Q_MODEL_DIR" --venv "$H2Q_VENV" --run pave --time 08:00:00
```

`--multinode-mode pipeline` (one model over nodes via Ray inside the allocation) is NOT_TESTED.

## 12. GH200

```bash
# build an aarch64 serving env ON a GH200 node first:
#   H2Q_VENV=/path/aarch64-venv scripts/local_qwen/setup_environment.sh
scripts/slurm/submit_job.sh --template gh200 --partition <PARTITION> --constraint <gh200-feature> \
    --model-dir "$H2Q_MODEL_DIR" --venv /path/aarch64-venv --run bench
```

## 13. Monitor progress

```bash
scripts/local_qwen/monitor.sh                           # servers, gateways (counts/inflight), GPUs, research queues
scripts/local_qwen/monitor.sh --watch 10
.venv/bin/harness2-qwen status
tail -f $H2Q_ROOT/logs/qwen-*.log                       # vLLM log
scripts/slurm/monitor_job.sh <JOBID> --follow           # Slurm
```

## 14. Stop servers you own

```bash
scripts/local_qwen/stop_server.sh --name qwen           # gateway qwen + server(s) qwen / qwen-<i>
scripts/local_qwen/stop_server.sh --all                 # everything YOU started through Harness²
scripts/local_qwen/stop_server.sh --all --dry-run
```

Ownership is verified (uid, host, boot, PID start time, vLLM cmdline, PGID). Nothing else is
ever signalled.

## 15. Resume an interrupted job

```bash
scripts/local_qwen/run_cite.sh --gate --prefix gate-prereg --samples 5   # same prefix: finished samples are skipped
cat research_pilots/phase7/results/queues/gate-prereg.json               # per-sample status/attempts/category
```

On Slurm, requeue, or resubmit with the same `--job-name`: the queue is keyed by job name.
`harness2` sweeps resume from their run directory: completed tasks are skipped, and changed
models or tasks are refused.

## 16. Confirm that no paid provider endpoint was contacted

```bash
scripts/local_qwen/verify_no_paid_calls.sh --expect-models qwen3-coder-30b-a3b-instruct-fp8 --openrouter-usage
scripts/local_qwen/audit_costs.sh --provider-usage
.venv/bin/harness2 --bench lab --model-profile local_qwen --local-only --print-config   # every role resolves to local-qwen
```

The verify script requires every gateway event to name an expected local model with cost 0. It
also reads OpenRouter's usage counters through the read-only key endpoint, so you can compare
them with the audit in doc 00. Local-only sessions have no other network route; see the
sandbox probes in doc 05.

## Using local Qwen from your own Harness² commands

```bash
eval "$(.venv/bin/harness2-qwen env --name qwen --with-key)"   # LOCAL_QWEN_BASE_URL / _MODEL / _API_KEY (local token)
export HARNESS2_LOCAL_ONLY=1 HARNESS2_LOCAL_GATEWAY_SOCKET=$H2Q_ROOT/state/gateways/qwen/gateway.sock
.venv/bin/harness2 --bench lab --subset <subset> --model-profile local_qwen --local-only --dry-run
```

- A local judge needs `--experimental-local-judge`, and its scores are not official.
- Official judges are refused in local-only mode.
- Full benchmark rollouts in local-only mode are NOT_TESTED (doc 07).
