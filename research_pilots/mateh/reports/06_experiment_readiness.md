# Implementation report and experiment readiness

Stage 1 is implemented with a fixed 40-task/three-seed manifest and runnable collection/analysis
scripts. **The natural smoke outcomes were unsuccessful**: both reached the end of the workflow,
both final rollouts lacked artifacts, all four proposals were no-edit, and strict composer validity
was 0/2. The pipeline records these failures. These results do not validate research hypotheses or
establish readiness for matched Prompt 2 composer interventions. Broad natural collection and
protocol/completion review are still needed. No arbitrary prevalence threshold was imposed.

## Files implemented

New research sources under `research_pilots/mateh/`:

- `config.py`, `cohort.py`, `collect.py`, `adapter.py`, `session.py`, `document_reader.py`: pinned
  model settings, deterministic task selection, native-renderer local rollout integration,
  persistent-server orchestration, concurrency/timeouts, isolated task-seed libraries/checkpoints.
- `io.py`, `provenance.py`, `boundary.ts`, `instrument_opencode.py`: private content-addressed
  storage, producer/source lineage, opt-in before/after middleware capture, and pinned-source overlay.
- `classify.py`, `audit.py`: exact diffs via existing bundle code; static/dynamic taxonomy,
  no-edit/fallback/missing records, source-context review sheets and adoption-file survival.
- `check_extraction.py`, `measurement.py`, `measure.py`, `reference.py`: compatibility,
  isolated checker execution, frozen manifests, complete four-way matrices, explicit nulls and
  fixed task-derived checks separately from candidate-authored diagnostics.
- `protocol.py`, `analyze.py`, `control.py`, `cli.py`: original strict validity versus behavior,
  optional format-only clarification/hashes, coverage/prevalence/dependency/comparability reports,
  monitoring and owned-process graceful stop.
- `fixtures.py`, `tests/test_mateh.py`, package initializers, `.gitignore`, immutable
  `manifests/natural-v1.json`, README and reports 00–06.

New shell entrypoints under `scripts/mateh/`: `audit_existing_runs.sh`, `prepare_cohort.sh`,
`run_smoke.sh`, `run_natural_cohort.sh`, `run_edit_classification.sh`, `run_measurement_audit.sh`,
`analyze_results.sh`, `monitor_experiment.sh`, `resume_experiment.sh`, `stop_experiment.sh`,
and shared `common.sh`.

Original Harness² modifications:

1. `harness2/local/sandbox.py`: opt-in private recorder/artifact mounts, existing document
   interpreter mount, and the declared no-subagent research configuration. Default runs have
   none of the new recorder/document mounts or research tool restrictions.
2. `harness2/local/gateway.py`: advertise the existing `max_concurrent_requests` value in status,
   allowing the research runner to verify its requested bound. Routing/scheduling is unchanged.
3. The ignored OpenCode dependency receives an idempotent optional source overlay at three
   after-hook sites. Its tracked generator/helper and installation hash record make it reproducible.

The core recursion, native INV/DOM prompts, composer evidence-weighing instructions, benchmark
scoring routes, GPU scheduler, billing/credentials and previous result files were not rewritten.
The initial separate HarnessAudit workspace contained user changes, all left intact. No commit/push.

## Actual data and measurement

Historical inventory: 8 natural benchmark proposal records, 1 nonempty candidate / 2 file edits,
1 valid no-edit candidate, 6 invalid/fallback cases. There are 122 separately classified controlled
executor records. See report 01 for task clustering and the one eligible human-review example.
The two smoke attempts add 4 natural no-edit candidates; no synthetic fixture enters that count.

Real raw/visible lineage is demonstrated in the private rollout `provenance.json` records and the
sanitized example saved alongside the generated reports. Exceptions/ambiguous attribution remain
unknown. Temporal continuation is not labeled causal influence. Expanded artifact snapshot and
frozen-context instrumentation was hardened after smoke and tested executably, without overwriting
or retroactively relabeling the original smoke evidence.

The six executable controlled cases pass. The arithmetic-checker example gives
`S00=1,S01=0,S10=1,S11=1`, old artifact effect 0, new effect 1, interaction 1.
Natural checker swaps are missing in these no-edit smoke cases; they are null rather than zero.
No hidden utility or official benchmark score was measured. The fixed battery checks artifact
contracts only; candidate-authored checkers do not become independent reference truth.

## Validation

Final test results, using the actual Harness² Python 3.12 interpreter:

| Suite | Passed | Failed |
| --- | ---: | ---: |
| New MATE-H contracts and executable isolation/lineage cases | 53 | 0 |
| Repository regression suite | 90 | 0 |
| Existing PAVE/CITE/offline/phase research suite | 88 | 0 |
| Total | 231 | 0 |

Ruff and `git diff --check` passed. Shell wrappers pass syntax checking. Test logs are archived
in ignored MATE-H results. Initial restricted runs encountered 4 local-socket permission errors
and legacy research output-write permission errors; isolated-copy setup initially lacked Git
metadata. These environment/setup issues were corrected for the final runs without changing
existing implementation/tests or old experimental outputs. No unresolved unrelated test failure.

Checkpoint verification made no new model requests, retained failed attempts, and did not overwrite
results. Unit tests cover completed-job skipping, interrupted identities, output isolation,
independent caches, immutable manifests, GPU restrictions, shutdown ownership, hidden-data exclusion,
missing-check handling and no hosted fallback.

## Resources and safety

The existing pinned Qwen/vLLM path served 230 local HTTP requests: 208 HTTP 200 and 22 HTTP 400;
all named the same pinned local model and recorded cost zero. Official hosted judges were disabled.
The local cost verifier returned `NO_PAID_ENDPOINT_CONTACTED_VIA_GATEWAY`.

Only the dedicated server on GPU 0 was started/stopped; its process identity/ownership and scheduler
reservation were checked by the existing lifecycle. The other GPUs were excluded. GPU 0 returned
to 0 MiB used after shutdown. Recorded allocation was about 40.7 GiB, startup about 35 seconds,
and total task workflow wall time about 631 seconds. GPU monetary cost and energy were not measured.
Slurm/A100/GH200/multi-node behavior is unverified on hardware.

## Launch and return data

Copy-paste commands for starting the capped persistent Qwen gateway, launching all 120 attempts,
monitoring, resuming, analyzing and stopping owned processes are in [README](../README.md#commands).
The full cohort was deliberately **not launched**.

Return the fixed manifest, experiment configuration/queue/gateway accounting, generated analysis
summary/report/review/measurement files, per-attempt worker/audit/call/provenance summaries including
failures, and reports 00–06. The exact file list is in [README](../README.md#send-back-for-prompt-2).
Keep raw trajectories, artifacts, prompts and frozen contexts private until reviewed/redacted.

Prompt 2 should be driven by those broader results. The current evidence is insufficient to estimate
natural observation-edit prevalence, checker-transfer coverage, or reliable composer-level effects.
