# 06 — Performance results (Phases H5, M)

Measured on 4 × L40S (this workstation) with `harness2-qwen bench`. Raw data:
`research_pilots/phase7/results/throughput.jsonl`.

**Workload.** Each request is agent-shaped: a shared ~2.9K-token system prefix, two tool
schemas, and a unique task. It is streamed with `max_tokens=256` and `ignore_eos`, so every
request decodes exactly 256 tokens. Each level runs 2 × concurrency requests (minimum 4) after a
warm-up request. GPU memory and utilization are sampled every 0.5 s via NVML.

The sweep was deliberately bounded: 6 configurations, 17 levels in total.

| configuration | conc. | ok | aggregate output tok/s | req/min | TTFT p50 (s) | TTFT p95 (s) | decode tok/s per stream | latency p50 (s) | max GPU mem (GiB) | mean util % |
|---|---|---|---|---|---|---|---|---|---|---|
| 30B-FP8, 1×L40S, 4 seqs | 1 | 4/4 | 122.9 | 28.8 | 0.128 | 0.136 | 131.0 | 2.08 | 40.2 | 92 |
| | 2 | 4/4 | 186.6 | 43.7 | 0.193 | 0.197 | 101.0 | 2.76 | 40.2 | 86 |
| | 4 | 8/8 | 298.0 | 69.8 | 0.223 | 0.229 | 80.4 | 3.45 | 40.2 | 97 |
| | 8 | 16/16 | 300.7 | 70.5 | 3.552 | 3.649 | 78.4 | 6.83 | 40.2 | 94 |
| same, through the gateway (UDS) | 8 | 16/16 | 304.3 | 71.3 | 3.397 | 3.584 | 79.1 | 6.64 | 40.2 | 98 |
| | 16 | 32/32 | 305.5 | 71.6 | 10.146 | 10.254 | 79.1 | 13.41 | 40.2 | 95 |
| **2 replicas** (GPU0+GPU2) via gateway, 4 seqs each | 4 | 8/8 | 369.7 | 86.7 | 0.203 | 0.219 | 100.6 | 2.76 | 40.2, 40.2 | 85, 92 |
| | 8 | 16/16 | 591.2 | 138.6 | 0.219 | 0.259 | 79.6 | 3.45 | 40.2, 40.2 | 100, 94 |
| | 16 | 32/32 | 602.0 | 141.1 | 3.457 | 3.624 | 78.5 | 6.72 | 40.2, 40.2 | 92, 92 |
| **TP=2** (GPU2+GPU3, same PCIe switch), 8 seqs | 1 | 4/4 | 127.2 | 29.8 | 0.687* | 1.041 | **165.7** | 2.23 | 25.4, 25.4 | 76, 81 |
| | 4 | 8/8 | 456.3 | 106.9 | 0.109 | 0.129 | 120.5 | 2.24 | 25.4, 25.4 | 96, 100 |
| | 8 | 16/16 | 754.0 | 176.7 | 0.154 | 0.166 | 100.2 | 2.71 | 25.4, 25.4 | 93, 99 |
| | 16 | 32/32 | 782.2 | 183.3 | 2.687 | 2.730 | 101.3 | 5.20 | 25.4, 25.4 | 96, 98 |
| 30B-FP8, 1×L40S, **8 seqs** | 8 | 16/16 | 403.2 | 94.5 | 1.155 | 1.183 | 64.4 | 5.16 | 42.5 | 81 |
| | 16 | 32/32 | 488.8 | 114.6 | 4.324 | 4.470 | 63.6 | 8.39 | 42.5 | 95 |
| 7B-BF16, 1×L40S, alone | 4 | 8/8 | 184.9 | 43.3 | 0.106 | 0.111 | 47.1 | 5.53 | 22.6 | 99 |
| 7B-BF16 + **co-tenant** job (8 GiB, 100 % SM matmul loop) | 4 | 8/8 | **83.0** | 19.5 | 0.156 | 0.201 | **21.1** | 12.31 | 31.5 | 100 |

\* The first TP=2 request included graph/allreduce warm-up.

Zero errors across 260 benchmark requests.

## What it means

- **Per-GPU throughput.** At equal concurrency, the per-GPU ranking is: 1 GPU with 8 seqs
  (≈489 tok/s/GPU) > TP=2 (≈391 tok/s/GPU) > a replica capped at 4 seqs (≈300 tok/s/GPU).
  The 4-seq replicas were KV-capped, not compute-capped. Replicas with 8 seqs each should reach
  ≈800–980 tok/s on two GPUs. That is an extrapolation from the single-GPU 8-seq result, not
  measured as a pair.
- **TP=2 on a PIX pair** has the best single-stream speed (166 vs 131 tok/s), the lowest TTFT
  under load, and leaves ~19 GiB free on each card. The cost is occupying two shared GPUs for
  one model.
- **The gateway adds no measurable overhead** (304 vs 301 tok/s; TTFT unchanged), and
  least-inflight routing split the load 29/28 across replicas.
- **The 30B-A3B MoE decodes faster per stream than the dense 7B** (80 vs 47 tok/s at
  concurrency 4), because only 3.3 B parameters are active per token. On this hardware the
  larger model is not slower.
- **Co-tenancy hurts a lot.** A compute-bound neighbour cut 7B throughput by 55 % and
  per-stream decode by 55 %, while TTFT rose only 50 %. This is why the scheduler rejects GPUs
  above `--max-gpu-util` and shared GPUs by default: low memory use is not the same as low
  contention.

## Task-level throughput (real Harness² sessions on one GPU, 4 seqs)

| workload | measured |
|---|---|
| CITE/PAVE composer session (frozen context, 7–15 tool calls) | 13–20 s each (median ≈ 15 s): ~240 sessions/hour serially |
| One complete Harness² task, k=1 (2 probes + composer + reflection, 4 executions) | 100 s, 87 model requests |
| Two tasks, k=2 (13 proposer + 4 selector sessions, 16 executions) | 338 s (≈21 tasks/hour serial), 372 model requests |
| OpenCode file-repair session (glob, read ×2, edit, bash) | 9.3 s, 7 model requests |

Composer prompts are about 10–13K tokens per request, and prefix caching makes repeated steps
cheap. Total prompt and completion tokens for the first gate session were 129 233 and 621
(10 requests, 9.0 s of model time).

## Defaults chosen (and why)

- **Shared workstation:** 1 GPU, 32K context, `--max-num-seqs 4`, 2 GiB reserve. That is ~40 GiB
  and leaves room, and 4 seqs covers the 1–2 concurrent composer sessions the pilots use.
- **Throughput runs on a host you can claim:** `--replicas N` on idle GPUs with
  `--max-num-seqs 8`, or TP=2 on a PIX pair for latency-sensitive interactive use.
- **Prefix caching is on.** Agent sessions resend a growing shared prefix. Context stays at 32K:
  the composer prompts are ≤ 15K, and longer contexts cost KV without benefit here.
- **Not adopted:**
  - fp8 KV cache: unvalidated for tool-call quality;
  - speculative decoding: none for this model;
  - CPU offload: slower.
