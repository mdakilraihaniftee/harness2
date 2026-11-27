# Natural edit inventory

Installed task discovery verified 65 JobBench tasks and 1,143 LAB tasks at the locally installed
pinned revisions. `manifests/natural-v1.json` fixes 40 tasks and seeds 17/23/41 before inference.
One JobBench task requiring an absent external dataset was marked unavailable and replaced from
the deterministic reserve list. No task was selected using an observed improvement/failure outcome.

The historical `runs/` inventory found:

- 8 natural benchmark INV/DOM candidate records across four saved LAB reproduction attempts.
- 1 nonempty valid natural candidate, with 2 file edits, adopted in the selected harness.
- 1 valid no-edit natural candidate.
- 6 invalid/fallback natural candidate records, retained with their errors rather than discarded.
- 122 controlled demo/word-count candidate records, excluded from natural prevalence denominators.

The nonempty historical candidate is from `lab-approved-005`, INV1: a system-prompt trigger and an
`office_documents` skill describing an installed interpreter/document workflow. An edited instruction
mentioning validation is not proof that a measurement-producing component changed. The deterministic
classifier's uncertainty and the source diff are available for review. Prior pre-plugin raw returns
are unavailable. PAVE/CITE injected replay pools are controlled data, never natural candidates.

The two new real local-Qwen smoke attempts added four no-edit candidate records. They did not add
nonempty natural edits. There is therefore only one eligible historical nonempty candidate for the
manual review sheet, not 30 invented examples. Review sheets support two reviewers, disagreement,
uncertainty and amended labels. Static roles are transparent heuristics, not human ground truth.

Task-level, candidate-level and file-level counts must remain separate; multiple proposals from
one task are correlated. The four historical attempts cover the same LAB task, and do not provide
four independent tasks. The 120-run manifest is a coverage target, not a guarantee of a conclusion.

The available two natural file edits classify as 1 BEHAVIOR_ONLY and 1 MIXED_OR_COUPLED;
there are 0 demonstrated POST_HOC_MEASUREMENT, 0 demonstrated IN_LOOP_MEASUREMENT and 0
UNKNOWN file edits in this tiny usable source sample. The candidate-level label is mixed.
This is an uncertain instruction change, not demonstrated measurement entanglement. Missing
fallback proposal evidence remains separate from these file-level denominators.
