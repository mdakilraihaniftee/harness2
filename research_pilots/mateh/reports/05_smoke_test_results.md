# Genuine local-Qwen smoke attempts

These are real installed benchmark inputs and model-backed OpenCode rollouts/proposals, not the
Phase 7 deterministic ledger executor. Model: pinned Qwen3-Coder-30B-A3B-Instruct-FP8 revision
`dcaee4d4dfc5ee71ad501f01f530e5652438fde0`, vLLM 0.33.0, one NVIDIA L40S (GPU 0), 32K context.
GPUs 1–3 were excluded by the existing scheduler. No other user's process was signalled.

| Experiment | Task / seed | Workflow wall time | Outcome |
| --- | --- | ---: | --- |
| smoke-v1 | JobBench petroleum_engineers/task1 / 17 | 68.1 s | Full base → proposals → probes → composer → final rollout; no final artifact; task partial/queue failed |
| smoke-lab-v1 | LAB bankruptcy-restructuring/draft-cash-collateral-stipulation / 17 | 563.3 s | Base produced two Word documents; full proposal/probe/composer/final path; no final artifact; task partial/queue failed |

Each generated two natural no-edit proposals. Both composers returned protocol-invalid unchanged
behavior. Strict validity is 0/2, and neither is counted as valid KEEP. The final output failure is
retained despite intermediate artifacts. Generated Word-like files are checked for container
parseability; a filename alone does not establish a valid document or legal correctness.

Rollout observation counts: 24 JobBench, 236 LAB. The original recorder matched raw pre-plugin
returns with post-plugin events; exceptions remain unknown. Native step-finish counters report
40 JobBench and 154 LAB successful model steps, not total HTTP request counts.

The dedicated gateway recorded 230 local-model HTTP requests: 208 status 200, 22 status 400;
3,076,829 input tokens and 44,691 output tokens. These totals include auxiliary OpenCode requests
and errors, which explains their difference from model-step counters. Every request named the
pinned local model and recorded cost 0. `verify_no_paid_calls.sh` returned
`NO_PAID_ENDPOINT_CONTACTED_VIA_GATEWAY`. Context overflows were observed and are a material
reliability limit, not silently discarded observations.

Server startup took approximately 35 s. Recorded GPU memory at smoke start was 41,609/41,727 MiB.
Only the dedicated `mateh-stage1` deployment was stopped after smoke testing; GPU 0 then reported
0 MiB used. This does not measure local GPU monetary cost or energy. No hosted inference was used
by the research pipeline. Slurm, A100, GH200 and multi-node execution were not exercised.

Resume was invoked with identical settings and without retrying failures: both checkpoints remained
failed, no new attempt directories/model requests were created. Unit tests additionally verify
skipping completed jobs and recovering interrupted identities with preserved attempt numbers.
The full 120-task-seed cohort was not launched. Later instrumentation hardening was validated by
executable tests; the two natural smoke attempts were not relabeled or overwritten afterward.
