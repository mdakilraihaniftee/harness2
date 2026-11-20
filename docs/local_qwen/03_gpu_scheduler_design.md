# 03 — GPU discovery and cooperative scheduler (Phases E–H)

Code: `harness2/local/gpu.py` (discovery and authorization), `scheduler.py` (eligibility and
placement), `locks.py` (advisory reservations), `catalog.py` (memory model). The CLIs are
`harness2-gpu status|select` and `harness2-qwen serve`. All scheduling logic is pure and
unit-tested with mocked GPUs and allocations.

## Discovery

NVML (`nvidia-ml-py`) is the primary source, with a parsed `nvidia-smi` CSV as the fallback.
Per GPU it collects:

- index, **UUID**, name, total/used/free memory, GPU and memory utilization, temperature;
- PCI bus id, which gives the **NUMA node** via sysfs;
- MIG mode and compute mode;
- compute processes, with **owner from `/proc/<pid>/status`**, or `None` when it isn't visible.

Utilization is the **maximum over several samples** (`--util-samples`, default 3), so one idle
instant cannot make a busy GPU look free.

## Identity model

- **UUID**: the stable identity, used for locks, logs and provenance.
- **index**: the NVML index, which equals the `nvidia-smi` index and PCI-bus order. Servers are
  launched with `CUDA_DEVICE_ORDER=PCI_BUS_ID`, so CUDA's numbering matches.
- **logical id** (what `--gpus` / `--exclude-gpus` mean):
  - on a **workstation**, the `nvidia-smi` index;
  - inside **Slurm**, the **allocation-local** index (position in the job's
    `CUDA_VISIBLE_DEVICES`). Slurm-local 0 is generally *not* physical GPU 0.
  - UUIDs (or unique UUID prefixes) are accepted everywhere and are unambiguous.

`harness2-gpu status` prints both the logical (`id`) and physical (`phys`) columns.

## Authorization comes before eligibility

| context | authorized GPUs |
|---|---|
| Slurm job with GPUs | only `SLURM_STEP_GPUS`/`SLURM_JOB_GPUS` (mapped by physical id to UUIDs). If NVML only sees the cgroup-allowed devices, those devices |
| Slurm job without a GPU request | **none**. The scheduler refuses even if GPUs look free |
| inherited `CUDA_VISIBLE_DEVICES` | exactly those devices (index or UUID tokens) |
| bare workstation | all visible GPUs are *candidates*; the policy below decides |

Free VRAM is never treated as permission. Inside an allocation, the server's
`CUDA_VISIBLE_DEVICES` is built from the allocation's own tokens, so visibility can only shrink.

## Eligibility

A GPU is eligible only if **all** of these hold:

1. it is authorized;
2. it is in `--gpus` (if given);
3. it is not in `--exclude-gpus` (the same id in both lists is an error);
4. MIG is not enabled (use a MIG UUID through the allocation instead);
5. compute mode is not Prohibited, and not Exclusive-and-busy;
6. it has no *exclusive* Harness² reservation by another user;
7. **no other user's process is running on it** unless `--allow-shared` is given;
8. sampled utilization is ≤ `--max-gpu-util` (default 50 %);
9. free memory is ≥ `--min-free-vram-gb`;
10. free − (memory held by *starting* Harness² servers) − `--reserve-vram-gb` (default 2) ≥ the
    model's estimated per-GPU peak.

Every rejection is reported with its reason (`NO_ELIGIBLE_GPU`, exit code 3).

## Memory model

Peak per GPU = weights/(TP·PP)·1.02 + KV + 0.6 GiB CUDA context + 1.5 GiB activations
+ 1.0 GiB CUDA graphs (+0.5 GiB NCCL when sharded) + 1.5 GiB safety.

- KV = (max_model_len + (max_num_seqs−1)·max_model_len/4) tokens × bytes/token.
- Hybrid models (Qwen3.5/3.6) add a fixed per-sequence state.

Checked against the measured L40S run: estimate 39.5 GiB, measured 39.6 GiB.

vLLM's `--gpu-memory-utilization` is a fraction of **total** memory that the instance will claim,
and startup fails if that is more than is currently free. The scheduler therefore sets it to
ceil(estimate/total), **capped** at floor((free − reserve)/total), and refuses when the estimate
does not fit. With `--memory-mode fill`, the instance instead claims up to free − reserve (max
0.92) for a larger KV cache, which is useful on dedicated nodes.

## Placement

- **TP escalation.** Try TP=1 first, then 2, 4 and 8, within `--max-gpus-per-replica`
  (default 2). TP is never set to 4 just because four GPUs exist.
- **Single-GPU ranking:**
  1. not shared;
  2. lower utilization bucket;
  3. **fragmentation-aware**: prefer a GPU whose same-switch partner is already unavailable,
     which keeps an idle PCIe pair free for someone who needs TP=2;
  4. best fit (smallest leftover);
  5. lowest id.
- **Groups** (TP>1) prefer the same NUMA node / PCIe switch (PIX pairs 0–1 and 2–3 here) and say
  so in their notes when they can't.
- **`--replicas N`** places N disjoint placements, one independent server each, behind one
  gateway.
- **`--mode manual --gpus 3,2 [--tp 2]`** uses exactly those devices, in order. If they're
  insufficient, it fails clearly; it never substitutes.
- **`--wait --poll-seconds S --timeout-seconds T`** re-snapshots every S seconds while holding
  nothing, stops before T is exceeded, reports reasons, and exits 3 on timeout or 130 on
  SIGINT/SIGTERM.

## Multi-user safety

- No process of another user is ever signalled. `stop` verifies uid, host, boot, PID start time,
  `vllm` cmdline and PGID, then signals only that group.
- The scheduler never resets GPUs and never changes clocks, persistence, compute mode or MIG.
  Nothing runs as root.
- Defaults are one GPU and one replica. All GPUs are never reserved implicitly.
- **Advisory locks** live in `/tmp/harness2-gpu-locks` (1777, sticky), one JSON file per
  reservation: UUID, user, host, boot id, PID, PID start time, PGID, reserved GiB, exclusive
  flag, purpose, state.
  - Taking a reservation and launching the server happen under an `flock` mutex, so two
    Harness² launchers can't double-book.
  - A reservation stops counting once NVML shows its process group using that memory.
  - A lock is **stale** only when provably dead (same host and boot, PID gone or reused). Locks
    from other hosts are never purged, and other users' lock files are never deleted (sticky dir).
  - These locks coordinate **only Harness² launchers**. Anything else is seen only through NVML.
    Where available, administrator mechanisms take precedence: Slurm GRES/cgroups, MIG, MPS.
- **Residual risk.** Another user can allocate memory after our server has started. vLLM
  pre-allocates its KV cache at startup, so later OOMs hit the *other* process or a
  growth-sensitive workload, never by silently shrinking ours. On busy hosts, raise
  `--reserve-vram-gb`.

## Verified on real hardware (this workstation)

- `--gpus 0,2,3 --exclude-gpus 1` → GPU 0. GPU 1 stayed at 0 MiB for the entire session,
  including 2-replica and TP=2 runs (GPUs 0/2/3 only).
- With GPU 0 occupied by our 30B server (4.8 GiB free), the 7B server was placed on GPU 2:
  GPU 0 was rejected for memory and GPU 1 as excluded.
- With a 100 %-utilization co-tenant job on GPU 2, `status` marked GPU 2 ineligible
  (utilization and memory) and GPU 3 eligible.
- Wait mode: with a load on GPU 3, `--gpus 3 --wait --timeout-seconds 30` exited 3 after 20 s with
  reasons. With `--timeout-seconds 180` it selected GPU 3 after 3 polls (30 s), once the load
  ended.
