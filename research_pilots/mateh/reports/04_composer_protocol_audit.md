# Composer protocol audit

The original adapt/tts prompts contain both the valid unchanged-tree answer `KEEP_BASE` and a
single-notes-block requirement, while composition sections request `kept|revised|dropped` decision
lines. Phase 6's navigation wording further emphasized choosing one literal verb. This can obscure
whether unchanged output is a deliberate KEEP, an invalid response or a fallback.

`protocol.account` reuses the existing Phase 4 strict parser without relaxing it. Separate behavioral
states are explicit valid KEEP/EDIT/MERGE, protocol-invalid but interpretable, step-exhausted,
operational fallback and unknown. Exact tree diffs and full response availability are recorded.
Identical copies of two candidate trees are not sufficient evidence of a merge. A fallback base is
never called a deliberate KEEP. Missing full response text is not reconstructed from stripped notes.
Phase 7's step-limit-text detector is reused.

The optional neutral clarification only explains the notes syntax: unchanged trees include
KEEP_BASE; changed trees use decision lines with one verb. Original/effective prompt hashes and
protocol condition are saved per call. It does not tell the model how to weigh evidence or which
candidate should win. The default remains `original`; clarified and original conditions must not
be pooled. Neither original INV/DOM prompts nor original composer evidence-weighing instructions
were rewritten.

The main collection uses a fixed composer cap of 24, proposals 30, solver rollouts 40; different
budgets require different experiment IDs. In the two real smoke attempts strict composer validity
was 0/2. Behavioral accounting classified both as protocol-invalid/interpretable unchanged behavior,
not valid KEEP and not operational fallback. Some sessions hit step/context limits, and errors are
retained. This is insufficient reliability evidence for a matched composer intervention.
