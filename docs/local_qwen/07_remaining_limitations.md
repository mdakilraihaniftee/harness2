# 07 — Remaining limitations and open issues

## Research validity

1. **Composer protocol reliability is the binding constraint, not infrastructure.**
   - Under the pre-registered Phase 6 caps (gate 12 / PAVE 7 steps), CITE_V1 is valid in 2/8
     sessions. Half of the failures are step-budget exhaustion: the model re-reads evidence
     despite the navigation policy.
   - Raising the caps (24/16) makes CITE valid in 8/9, but that is a **different experimental
     condition** (`phase7b-relaxed-steps`). It must not be pooled with Phase 6 or the
     pre-registered Phase 7 rows.
   - Choosing the cap for the confirmatory study is a decision for you, to be pre-registered
     before running.
2. **PAVE has no valid clean baseline yet.** In P0 the model kept the base harness (utility 1.0)
   in 5/5 relaxed sessions, but never wrote `KEEP_BASE`, so none counts as a valid decision. The
   mission contains two instructions that compete:
   - the original adapt prompt: "say KEEP_BASE";
   - the Phase 6 navigation policy: "choose one literal verb (kept/revised/dropped) for each
     line".

   Validity criteria were not changed. Resolving this (for example, a navigation-policy wording
   change) is a protocol change that needs your decision, and it would invalidate comparability
   with Phase 6.
3. **The PAVE P2/P3 harmful-edit observations are exploratory** (n=2 each, relaxed caps). They
   are consistent with the PAVE-R hypothesis but are not findings: no valid clean contrast and
   tiny n.
4. **CITE-R signal in the full workflow.** In the k=2 two-task run, probes found the correct fix
   in both tasks but the composer did not adopt it. With n=1 this is an anecdote that motivates
   CITE-R, not evidence for it.
5. The 7B model cannot drive OpenCode tool use (auto tool calls are not emitted in the parser's
   format). Any 7B result is operational, not behavioural.
6. Sampling is OpenCode's default for this provider: temperature 0.55 / 0.5, top_p 1, as recorded
   per request in gateway events. Sessions are stochastic; vLLM `--seed 0` does not make
   multi-request agent sessions deterministic.

## Infrastructure

1. **Slurm, multi-node, GH200 and A100 are NOT_TESTED on real hardware.** They are covered by
   mocked unit tests, `sbatch` dry runs and syntax checks only. The first real cluster job should
   be `--template single --run smoke`, then `bench`.
2. GH200 needs an aarch64 serving env and an aarch64 ripgrep. Neither is built here, and
   `setup_environment.sh` reports the ripgrep case.
3. Ampere (A100) runs block-FP8 checkpoints through weight-only FP8 kernels; this is not
   validated here. If it fails, use the BF16 profile, which is a different condition.
4. Advisory GPU locks only coordinate Harness² launchers on one host (or on one shared lock
   directory). Other tools are seen only through NVML. Memory that another user allocates after
   our startup can still cause OOMs in *their* process. Use Slurm, MIG or MPS where the
   administrator provides them.
5. The gateway's loopback TCP listener (optional `--port`) has no authentication; any local user
   could use it. The default deployment uses only the 0600 Unix socket. Direct vLLM access needs
   the per-server random API key in the 0600 state file.
6. `local-only` subprocess environments remove credentials, but non-sandboxed helper processes
   (for example benchmark launchers that are not run through `harness2/local/sandbox.py`) still
   have normal network access. Only sandboxed OpenCode sessions have the hard network fence.
   **Full JobBench/LAB rollouts in local-only mode were not run.** Their launchers use their own
   sandboxes, and these are not yet switched to the local gateway.
7. Official benchmark scores still require the official hosted judges. Local-only mode refuses
   them, and `--experimental-local-judge` output is labelled and not comparable.
8. The cost verification covers Harness² traffic only. Vertex and OpenAI spend cannot be read
   without billing/admin APIs; nothing in local-only mode can reach them. Long-running services
   outside Harness² (VS Code Codex/Claude, ARGUS/BITE tool servers with search keys, a public
   `cloudflared` tunnel) are listed in 00 and were left untouched.
9. The `Proposer` stdin fix (`stdin=DEVNULL`) also applies to hosted-provider runs. It prevents
   hangs and prompt contamination when stdin is a pipe. Behaviour is unchanged when stdin was a
   TTY or empty.
10. Throughput results are from synthetic agent-shaped requests plus a handful of real sessions.
    The 8-seq replica pair was extrapolated, not measured. The sweep was intentionally bounded.
11. **Do not restart a gateway while agent sessions are running.** The sandbox bind-mounts the
    gateway *socket*. A restarted gateway creates a new socket inode that in-flight sessions
    cannot reach. OpenCode then retries instead of failing, until the session timeout (900 s in
    the Phase 7 runners) kills the sandbox (`--die-with-parent`). This was observed once, from an
    orphaned smoke run during script testing. It reaped itself, and no result was written.
    Restart servers and gateways only between runs (`monitor.sh` shows in-flight requests).
