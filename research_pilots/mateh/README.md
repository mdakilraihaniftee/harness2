# MATE-H stage 1

Implemented in `/home/ai5377/harness2`, not the separate HarnessAudit checkout.
Read [the implementation report](reports/06_experiment_readiness.md) and
[the smoke results](reports/05_smoke_test_results.md) before running the cohort.

The dataset is an exploratory natural-edit collection, not an intervention comparison.
The two development smoke attempts reached the full recursion workflow but both final rollouts
failed to deliver artifacts, both composers violated their output protocol, and all four natural
candidate proposals kept the harness unchanged. These are retained failures, not successful task
results. A valid no-edit proposal is an observation. The existing historical inventory contains
one nonempty natural benchmark candidate. No prevalence or hypothesis conclusion is warranted.

## Execution configuration

The fixed manifest selects 20 of 65 installed JobBench tasks and 20 of 1,143 installed LAB tasks,
with seeds 17, 23, 41: 120 task-seed attempts. Selection uses seeded domain cycling, without
outcome filters. One explicit missing external dataset caused a recorded deterministic replacement.
The manifest includes installed revisions, task/source hashes, reserve order and all exclusions.
WorkBuddy has no verified local-only container route and is excluded.

Default settings are parallel recursion, k=1, pinned `local_qwen` FP8 profile, original benchmark
prompt packs (JobBench `tts`, LAB `adapt`), original composer protocol, 24 composer steps,
30 proposal steps, 40 solver steps, 1 concurrent task, and 2 concurrent model requests.
Seeds enter independent run/cache namespaces; OpenCode does not expose a per-request random
seed, so these identify independent stochastic repetitions, not reproducible GPU random streams.

`LocalBenchmarkAdapter` uses the original task discovery, prompts, tree validation, harness
renderers, recursion, selection and experience reflection. It substitutes a network-isolated
rollout launcher for the unverified benchmark network paths. Each task-seed gets its own library.
The declared execution configuration is `MATEH_LOCAL_SANDBOX_NATIVE_RENDERERS_V1`:

- Only the existing local gateway socket is reachable; no hosted provider fallback exists.
- Subagents and web tools are disabled consistently to bound model concurrency and enforce the
  local-only configuration. The research adapter rejects subagent candidate components.
- LAB's existing native renderer supplies skills and scripts. `read_doc.py` uses a fixed local
  reader and the already-installed LAB document libraries inside the same network sandbox.
- The original INV/DOM and composer evidence-weighing instructions are unchanged. An optional
  `--protocol clarified-v1` changes formatting only, and records both prompt hashes. It is a
  separate condition and must not be pooled with `original` results.
- No official benchmark judging is launched. Fixed filename/container checks are **derived local
  validation**, not official scores or hidden utility.

The smoke runs exposed context overflows and weak completion/protocol reliability. Changing
context size, budgets, prompt pack or protocol requires a new experiment ID and separate reporting.
Do not assume a successful infrastructure health check makes this model reliable on these tasks.

## Commands

Run from the target checkout, using its actual Python 3.12 interpreter. No installation or model
weight download is needed. Output directories below are new; choose another version suffix if
an audit/analysis output already exists. Source/manifests remain reviewable; raw results are ignored,
mode 0700 directories and 0600 files. Do not send raw traces without reviewing their contents.

```bash
cd /home/ai5377/harness2
export PYTHONDONTWRITEBYTECODE=1

# 1. Read existing results, without inference. Includes failed/invalid/no-edit proposals.
scripts/mateh/audit_existing_runs.sh \
  --roots runs \
  --output research_pilots/mateh/results/existing-audit-v2

# 2. Verify/reuse the immutable 40-task manifest; it was saved before inference.
scripts/mateh/prepare_cohort.sh \
  --output research_pilots/mateh/manifests/natural-v1.json

# Optional preview: exactly 120 task-seed jobs, no model calls or server launch.
scripts/mateh/run_natural_cohort.sh --experiment-id natural-v1 --dry-run

# 3. Install the opt-in, pinned-source OpenCode boundary overlay (idempotent).
.venv/bin/python -B -m research_pilots.mateh.instrument_opencode \
  --record research_pilots/mateh/results/instrumentation-final-v1.json

# Reuse the existing scheduler and pinned model. GPU 1 is excluded.
# This launches ONE eligible GPU from 0,2,3, never evicts existing processes.
# Use a different free port/name if 8200 or this deployment name is occupied.
H2Q_GATEWAY_MAX_REQUESTS=2 scripts/local_qwen/start_server.sh \
  --name mateh-collect --gpus 0,2,3 --exclude-gpus 1 --port 8200 \
  --max-num-seqs 4 --max-model-len 32768
export HARNESS2_LOCAL_GATEWAY_SOCKET=/scratch/$USER/harness2-qwen/state/gateways/mateh-collect/gateway.sock

# 4. One real smoke attempt on the preregistered first task. No synthetic edit injection.
scripts/mateh/run_smoke.sh --experiment-id smoke-user-v1 \
  --gpu-allowlist 0,2,3 --exclude-gpus 1
# A second benchmark, if desired; still only one selected task-seed:
scripts/mateh/run_smoke.sh --experiment-id smoke-user-lab-v1 --benchmark lab \
  --gpu-allowlist 0,2,3 --exclude-gpus 1

# 5. Full natural cohort, to be launched manually. Does not start a server per task.
scripts/mateh/run_natural_cohort.sh --experiment-id natural-v1 \
  --gpu-allowlist 0,2,3 --exclude-gpus 1 \
  --max-concurrent-tasks 1 --max-model-requests 2

# 6. Resume with exactly the same settings and manifest.
# Completed jobs skip; failed/interrupted jobs use NEW attempt directories with the SAME seed.
scripts/mateh/resume_experiment.sh --experiment-id natural-v1 \
  --gpu-allowlist 0,2,3 --exclude-gpus 1 \
  --max-concurrent-tasks 1 --max-model-requests 2

# To inspect a checkpoint without retrying failed cases, invoke collect with --resume only.
# Configuration changes are refused; choose a new experiment ID for changed settings.

# 7. Regenerate coverage, prevalence, measurement and review reports into a new directory.
scripts/mateh/analyze_results.sh \
  --experiment research_pilots/mateh/results/natural-v1 \
  --output research_pilots/mateh/results/natural-v1-analysis-v1

# Optional standalone classification of the historical inventory.
scripts/mateh/run_edit_classification.sh \
  --input research_pilots/mateh/results/existing-audit-v2/candidates.json \
  --output research_pilots/mateh/results/existing-classification-v2.json

# Four-way checker replay for a specific attempt. Substitute its actual stable run ID.
# Missing checkers remain missing; arbitrary candidate Python is never run on the host.
.venv/bin/python -B -m research_pilots.mateh.measure --help
# scripts/mateh/run_measurement_audit.sh \
#   --pairs research_pilots/mateh/results/natural-v1/runs/RUN_ID/attempt-001/measurement_pairs.json \
#   --output research_pilots/mateh/results/measurement-RUN_ID-v1.json

# 8. Progress, completion throughput, errors, ETA and GPU/server state.
scripts/mateh/monitor_experiment.sh --experiment research_pilots/mateh/results/natural-v1

# 9. Stop assigning work; active tasks drain with bounded timeouts and checkpoint.
scripts/mateh/stop_experiment.sh --experiment research_pilots/mateh/results/natural-v1
# After tasks finish, stop only this dedicated, owned deployment:
scripts/local_qwen/stop_server.sh --name mateh-collect
```

For two task workers, use a **new experiment ID** and pass `--max-concurrent-tasks 2` consistently
to launch and resume. Keep `--max-model-requests 2` and the gateway cap at 2; requests queue rather
than reroute. The runner verifies the actual gateway server revision and GPU IDs/UUIDs against
the allowlist/exclusions. Do not restart a bound gateway during active sessions.

The runner supports explicit benchmark/seed subsets, `--mode sequential`, k, profile, prompt pack,
protocol, proposal/composer/solver steps, task/session timeouts, dry-run, concurrency and resume.
Use `scripts/mateh/run_natural_cohort.sh --help` for the complete CLI. The controlled cohort pins
one model profile intentionally; different checkpoints are separate future conditions.

## Verification

```bash
.venv/bin/python -B -m unittest discover -s research_pilots/mateh/tests -v
.venv/bin/python -B -m research_pilots.mateh.fixtures \
  --output research_pilots/mateh/results/controlled-user-v1
.venv/bin/ruff check --no-cache .
git diff --check
```

Executable tests need Linux bubblewrap/user namespaces and local mock socket permission.
Legacy research tests regenerate prior fixture files. Run them in an isolated checkout/copy,
not over saved experimental artifacts. The implementation verification used an isolated `/tmp`
copy with the same Python interpreter and installed benchmark dependencies.

`boundary.ts` captures successful native/MCP/task tool returns before and after the middleware
hook chain. A file hash proves content identity, not correctness or causal independence. Tool
exceptions have missing pre-hook records. Later chat-message transformations are a separate
unobserved boundary. Script invocation recognition requires an actual Python execution command;
reading script source is not execution. Summaries/context copies retain original source IDs.
Unknown attribution, agent receipt, causal influence and unavailable oracle values remain null.

Post-hoc checker extraction supports a narrow Python `artifact-directory -> JSON score` contract.
Unknown or unsafe scripts remain unsupported. Compatible checks run in a fresh bubblewrap namespace
with read-only artifacts, no network, no home/task/oracle mount, and CPU/memory/time/output limits.
Scalar effects require the SAME explicit semantics ID for both checkers; verdicts are otherwise
retained without subtraction. Candidate checks are diagnostic, never independent reference truth.
The fixed task-derived battery is stored separately. No-check cases have null measurements.

## Send back for Prompt 2

Send the following after the cohort, with secrets/personal material reviewed:

- `results/natural-v1/configuration.json`, `queue.json`, and `gateway_accounting-*.json`.
- `results/natural-v1-analysis-v1/{summary.json,report.md,attempt_coverage.json,measurement.json,manual_review.json}`.
- Each selected attempt's `job.json`, `run_start.json`, `worker_result.json`, `source_identity.json`,
  `audit_result.json`, `calls.json`, and `measurement_pairs.json`, including failures.
- `reports/00_*.md` through `reports/06_*.md` and the unchanged task manifest.
- The completed human-review labels/disagreements. Fewer than 30 eligible edits is reported honestly.

Keep raw `traces/`, full artifact contents, model missions/responses and frozen contexts private by
 default. Share selected redacted examples only when needed. Preserve the complete local experiment
 tree for reproducibility and future frozen-context interventions.
