# 01 — Hardware and model selection (Phase B)

## Hardware actually present (discovered, not assumed)

| item | value |
|---|---|
| host | `gcis-mkwics-rl`, x86_64, 64 CPUs, 503 GiB RAM, no Slurm |
| GPUs | 4 × **NVIDIA L40S** (Ada, sm_89, native FP8). 46 068 MiB each = 45.0 GiB; NVML reports **44.5 GiB free** when idle |
| topology | GPU0–GPU1 behind one PCIe switch (PIX, NUMA 0); GPU2–GPU3 behind another (PIX, NUMA 1); cross pairs are SYS. **No NVLink** |
| driver | 615.71.10, CUDA UMD 13.4; system `nvcc` is 12.6 (not used) |
| storage | weights + serving env on node-local NVMe (`/scratch/ai5377/harness2-qwen`, 1.6 TB free); `/home` is 95 % full and is deliberately not used for weights |

The brief said "L40, ~45 GB". The cards are L40S. Both are 48 GB-class Ada parts, and the L40S
is the one with the higher tensor throughput.

## Candidates (all official Qwen repositories, pinned revisions, Apache-2.0)

Sizes are the exact sum of `*.safetensors` at the pinned revision (HF API). KV bytes/token are
computed from `config.json` (2 × attention layers × KV heads × head_dim × 2 bytes, BF16 KV).

| key | repository @ revision | total / active params | precision | weights | KV / token | tool parser | reasoning | context |
|---|---|---|---|---|---|---|---|---|
| **qwen3-coder-30b-a3b-fp8** (primary) | `Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8` @ `dcaee4d4dfc5ee71ad501f01f530e5652438fde0` | 30.5 B / 3.3 B (MoE 128 experts, 8 active) | FP8, fine-grained block-128 | 31.18 GB (29.0 GiB) | 96 KiB (48 layers × 4 KV heads × 128) | `qwen3_coder` | none (non-thinking) | 262 144 native |
| qwen3-coder-30b-a3b-bf16 | `Qwen/Qwen3-Coder-30B-A3B-Instruct` @ `b2cff646eb4bb1d68355c01b18ae02e7cf42d120` | same | BF16 | 61.07 GB (56.9 GiB) | 96 KiB | `qwen3_coder` | none | 262 144 |
| qwen3.6-35b-a3b-fp8 | `Qwen/Qwen3.6-35B-A3B-FP8` @ `c653bba46dfa06e9658dcc0b0dc87fe4685f14a2` | 35 B / 3 B (256 experts, 8+1 active; hybrid Gated-DeltaNet) | FP8 block-128 | 37.46 GB (34.9 GiB) | 20 KiB (only 10 of 40 layers keep KV) + fixed per-sequence DeltaNet state | `qwen3_coder` | `qwen3` (thinking by default) | 262 144 |
| qwen3.5-35b-a3b-fp8 | `Qwen/Qwen3.5-35B-A3B-FP8` @ `9d1823d2dee688a6b25e77009dc727688c44936e` | same architecture as 3.6 | FP8 | 37.46 GB | 20 KiB | `qwen3_coder` | `qwen3` | 262 144 |
| qwen2.5-coder-7b-instruct (you asked for a 7B) | `Qwen/Qwen2.5-Coder-7B-Instruct` @ `c03e6d358207e414f1eca0bb1891e29f1db0e242` | 7.6 B dense | BF16 | 15.23 GB (14.2 GiB) | 56 KiB | `hermes` | none | 32 768 native |
| qwen3-8b | `Qwen/Qwen3-8B` @ `b968826d9c46dd6066d109eabc6255188de91218` | 8.2 B dense | BF16 | 16.38 GB | 144 KiB | `hermes` | `qwen3` | 32 768 native (40 960 max) |
| qwen3-4b-instruct-2507 (debug only) | `Qwen/Qwen3-4B-Instruct-2507` @ `cdbee75f17c01a7cc42f958dc650907174af0554` | 4 B | BF16 | 8.04 GB | 144 KiB | `hermes` | none | 262 144 |
| Qwen3-Coder-Next (rejected) | `Qwen/Qwen3-Coder-Next-FP8` @ `da6e2ed2…` | — | FP8 | 80.4 GB | — | — | — | too large for one 48 GB card; would need TP≥2 at FP8 |

**How the parsers were verified** (not guessed):
- The Qwen3-Coder chat template emits `<tool_call><function=…><parameter=…>` XML. That is the
  grammar of vLLM's `qwen3_coder` parser, which is registered in the installed vLLM 0.33.0.
- The Qwen3.5/3.6 model cards give `--tool-call-parser qwen3_coder --reasoning-parser qwen3` and
  `--language-model-only` verbatim.
- The Qwen2.5/Qwen3-dense templates emit JSON inside `<tool_call>`, which is the `hermes` grammar.

The chat template is always the one shipped in the checkpoint's `tokenizer_config.json`, and
vLLM's default is to use it.

### Feasibility

The FP8 rows were measured on L40S. Everything marked *estimate* is the scheduler's memory
model applied to the target card and was **not run**.

| model | 1 × L40S (45 GiB) | 2 × L40S | A100 40 GB | A100 80 GB | GH200 |
|---|---|---|---|---|---|
| 30B-A3B FP8 | **yes (measured)**: 39.6 GiB at 32K × 4 seqs; 42.5 GiB at 32K × 8 seqs | **yes (measured)**: TP=2, 25.4 GiB/GPU | estimate: no at TP=1 (29 GiB weights + KV + overhead > 40 GB with headroom); TP=2 yes. Ampere has no FP8 tensor cores, so vLLM uses weight-only FP8 (Marlin) kernels. Block-FP8 support on Ampere: **NOT_TESTED** | estimate: yes, TP=1 (weight-only FP8 path, NOT_TESTED) | estimate: yes, TP=1, native FP8 (Hopper); HBM size discovered at runtime |
| 30B-A3B BF16 | no (57 GiB weights) | estimate: yes, TP=2 (~30 GiB/GPU + KV) | estimate: TP=2 tight, TP=4 comfortable | estimate: yes, TP=1 (~68 GiB at 32K × 4) | estimate: yes, TP=1 |
| 3.6-35B-A3B FP8 | estimate: marginal (≈41.5 GiB at 32K × 4; the card recommends ≥128K context for thinking, which does not fit) | estimate: yes, TP=2 | TP=2 | TP=1 | TP=1 |
| 2.5-Coder-7B BF16 | **yes (measured)**: 22.6 GiB at util 0.50 | n/a | yes | yes | yes |

## Choice

**Primary: `Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8` @ `dcaee4d4…`, served by vLLM 0.33.0 with
`--tool-call-parser qwen3_coder`.**

- It is purpose-built for agentic coding and tool use, and it is non-thinking. Responses carry
  no `<think>` blocks to strip, which helps the strict `<notes>` grammar and keeps token use low.
- At FP8 it fits on **one** L40S with real KV headroom: 104 400 tokens of KV at 32K × 4 seqs. One
  GPU is the cooperative default on a shared workstation.
- FP8 block-128 is the official Qwen quantization, and the L40S runs it natively. The model card
  says FP8 metrics are "nearly identical" to BF16. That is not assumed to hold for tool calling:
  tool calling was **re-verified** here (Level 2: 9/9 checks, real OpenCode tool sessions).
- Qwen3.6-35B-A3B is newer and probably stronger, but it thinks by default and wants ≥128K
  context. On one L40S that does not fit with headroom, so it would need TP=2, which costs twice
  the shared GPUs. It is kept as a separately labelled profile (`local_qwen36`), downloaded only
  on request.

### Measured footprint of the primary

These were measured, not estimated (vLLM log plus NVML):

| setting | weights | KV cache | total process | `gpu_memory_utilization` |
|---|---|---|---|---|
| 1 × L40S, 32K ctx, 4 seqs | 29.11 GiB | 9.56 GiB = **104 400 tokens** (3.19 × 32K) | **40 533 MiB (39.6 GiB)**; scheduler estimate 39.5 GiB | 0.88 |
| 1 × L40S, 32K ctx, 8 seqs | 29.11 GiB | 129 184 tokens | 42.5 GiB | 0.94 |
| TP=2 (GPU2+3), 32K, 8 seqs | ~14.6 GiB/GPU | 9.04 GiB/GPU | 25.4 GiB/GPU | 0.54 |

Cold start is 35–60 s from local NVMe once FlashInfer kernels are precompiled (12 s of that is
weight loading).

### The 7B you suggested: measured, and not recommended for agent/composer roles

`Qwen2.5-Coder-7B-Instruct` serves fine (22.6 GiB; long-context needle retrieval passes). But with
`tool_choice: "auto"` it writes tool calls as a markdown JSON code block instead of the
`<tool_call>` tags the `hermes` parser expects. Smoke result: **6/9**. Auto tool calls fail,
both streamed and non-streamed, while forced `tool_choice` works through guided decoding.

OpenCode relies on automatic tool choice. In two CITE_V1 composer gates the 7B made **zero tool
calls** and never opened the evidence, so both were operational failures. It is kept as the
`local_qwen_7b` profile for cheap plumbing and debugging only. Any result from it is a different
experimental condition.

## Profiles (`model_profiles.toml`)

| profile | model | use |
|---|---|---|
| `local_qwen` | 30B-A3B FP8 | **default for all research runs** |
| `local_qwen_bf16` | 30B-A3B BF16 | higher-precision condition (TP=2 on L40S; A100-80/GH200 TP=1) |
| `local_qwen36` | Qwen3.6-35B-A3B FP8 | higher-quality / thinking condition (TP=2) |
| `local_qwen_7b` | Qwen2.5-Coder-7B | debug / plumbing only |

Every profile has `local_only = true`. The model id, revision, quantization and tool parser
enter the model-config fingerprint, so different conditions never share run directories or
caches: `local_qwen` = `efbe3c094a70a048`. The endpoint port does not enter the fingerprint.
