# Architecture and data audit — 2026-11-20

The requested repository is `/home/ai5377/harness2`. The initial CWD was the separate
`/home/ai5377/HarnessAudit`; both READMEs and the relevant local-Qwen docs were read before editing.
Harness²'s initial Git status was clean. No commit/push was made; prior PAVE/CITE results were
preserved. Existing tests that regenerate fixture results were run in an isolated temporary copy.

| Concern | Actual implementation / boundary |
| --- | --- |
| Base harness | `JobBenchAdapter.base_harness()` returns `third_party/jb_runner` tree; LAB composes a native skill-mode base under its runs root |
| Candidate generation | `core.recursion._run_stage`, original `prompts.propose` INV/DOM jobs, harvested `context/harness`, validation, two stage attempts, fallback explicitly recorded |
| Sampling | Parallel k=1 is a real complete step: one base, INV/DOM probes, one composed rollout; 4 rollouts and 3 improvement sessions, plus experience reflection where selection succeeds |
| Candidate storage | Per-task `harnesses/{base,inv1,dom1,agg1}` (or sequential checkpoints); exact edits reuse `research_pilots.bundles.edits_from` |
| Evidence | `core.context.build`: task, source, rollout traces, deliverable contents, pool trees/rollouts, decisions and same-domain library; hidden grader tripwires already present |
| Execution traces | OpenCode JSONL `part.state.output` and `error`; substrate renders these for composition |
| Raw boundary | `dependencies/opencode/packages/opencode/src/session/prompt.ts`: tool return, then `plugin.trigger('tool.execute.after', ..., result)`, then returned/persisted agent-visible output |
| Plugin scope | Native tools, MCP results and task-tool return each have distinct after-hook invocation sites; no prior independent pre-hook recording was found |
| Scripts / guardrails | Scripts run via agent tool commands; guardrails/instructions affect subsequent actions; static presence is insufficient to establish invocation or observation modification |
| Artifacts | Original LAB run `output/`; JB model-output directory. Research adapter freezes per-rollout `output/` before composer extraction |
| Adoption / experience | `core.selection`, `reflect_adoption`, `core.library.Library`; selected tree and cue/lesson/evidence stored by domain/mode; research task-seeds use isolated libraries |
| Runtime / routing | Existing `model_profiles.toml`, `model_config.py`, `local.guard`, `local.sandbox`, UDS relay, gateway, server lifecycle and GPU scheduler |

The original saved event stream is already **after** harness middleware. It cannot establish the
raw return for a modified plugin. The narrow opt-in overlay records both sides of that hook chain.
It does not patch the recursion algorithm, rewrite INV/DOM prompts, or change composer evidence
weighting. Recorder failures are logged out-of-band without changing the delivered tool response.
A missing record is unknown provenance. The source-controlled overlay installer checks exact
pinned-source anchors; its pre/effective/helper hashes are recorded.

This raw boundary is the tool implementation's return, not a claim to have recovered every external
API's original wire bytes: builtin tools may already truncate/format output. Tool exceptions and
later message transformations are not fully instrumented. Multiple registered plugins are tracked
as a chain when individual attribution is unavailable. Raw storage is private and content-hashed;
it is not an adversarial tamper-proof store against arbitrary code running as the same OS user.

Phase 7's local demo used a deterministic executor with real Qwen improvement sessions. It is a
controlled fixture, not a natural JobBench/LAB task. Its benchmark launchers were explicitly documented
as not yet using the local gateway. The new research-only adapter retains native renderers and
adds the existing empty-network sandbox; its execution configuration is separately named. Original
benchmark launchers remain unchanged. WorkBuddy remains unavailable on the local-only path.

Core changes are limited to opt-in sandbox mounts/configuration for private boundary recording,
per-observation artifact hashes and installed document libraries, plus a read-only gateway capacity
field. The scheduler and server ownership checks are preserved. The ignored OpenCode checkout gets
an optional overlay generated from tracked research sources.
