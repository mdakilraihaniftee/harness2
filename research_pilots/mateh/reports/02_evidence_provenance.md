# Evidence producer provenance

`provenance.Observation` records execution/candidate/task identity, harness hash, step/time,
producer category/component/version, content hash, raw source IDs and parent observation IDs.
It also records known modified-producer status, replay/in-loop status, continuation, artifact/trace
references, raw-versus-visible differences, artifact snapshots, and explicitly nullable causal fields.

A raw tool source gets a stable execution+call identity. Middleware output and summaries inherit
source IDs rather than becoming independent confirmations. Temporal narration ancestry is labeled
`TEMPORAL_ONLY`; it does not claim a demonstrated semantic summary relationship. Composer context
copies retain underlying source/observation references and are not independent evidence.

The real JobBench and LAB smoke rollouts yielded 24 and 236 normalized observations, respectively,
in the initial instrumentation version. The raw-to-visible pairs were matched using OpenCode's
sessionID/callID. These counts concern rollout evidence; successful model-step counters also include
proposal/composer sessions. A real redacted example is saved with the generated implementation report.

Important limits:

- A raw native-tool result can already contain tool-owned processing/truncation.
- Harness script stdout is not treated as an independent external observation.
- Tool errors without a captured successful return have unknown raw provenance.
- Plugin attribution can identify the registered chain without identifying which plugin produced
  a particular change. A registered producer edit need not actually change its output.
- Continuation and later artifact changes establish ordering only. Causal responsibility stays null.
- Agent receipt is unknown without additional message-level evidence.
- Per-hook artifact snapshots and frozen proposer-context archival were added during hardening
  after these two smoke attempts. Their executable tests pass; they were not validated in another
  natural model run. Original smoke outputs are preserved rather than retroactively altered.

Raw traces stay under ignored private results paths. Human-facing review sheets remove obvious
credentials/emails and home paths; automated redaction is not a guarantee that arbitrary personal
information is removed. Raw material is not automatically published or copied into composer context.

See [the real sanitized raw/visible record](02_example_provenance.json); it contains hashes and lineage, not raw response contents.
