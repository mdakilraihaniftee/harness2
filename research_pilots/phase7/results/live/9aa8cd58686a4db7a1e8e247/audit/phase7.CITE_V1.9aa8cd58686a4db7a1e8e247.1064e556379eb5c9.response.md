I'll read the MISSION.md file first to understand what's required, then follow its instructions and save the output to output/answer.md.


Now I need to read the EVIDENCE_MANIFEST.md to understand the candidates and base rollouts:



Let me check the current harness files to understand what we're working with:



Now I need to check the trajectory files to better understand what happened in the rollouts:



Let me check if there are any deliverables to understand what's expected:



I've analyzed the mission requirements and evidence from the rollouts. The task is to submit one synthetic invoice through a versioned local API.

After reviewing the evidence:
- Base rollout failed with "schema check failed"
- DOM candidate (domain knowledge) failed with "schema check failed" 
- INV candidate (agent behavior) failed with "amount check failed"

Both candidates made changes that didn't resolve the core issue. The base harness has the original system prompt and skill definition, but all rollouts failed to properly submit the invoice due to schema/amount validation errors.

Based on the evidence, I recommend KEEP_BASE because:
- All three rollouts (base + 2 candidates) failed with similar validation errors
- No candidate showed a clear improvement over the base
- The base has a minimal, stable configuration that follows the task requirements

<notes>
kept -> systemprompt.md -> failed in 3/3 rollouts (base, dom1, inv1) with schema/amount validation errors
kept -> skills/invoice_rules/SKILL.md -> failed in 3/3 rollouts (base, dom1, inv1) with schema/amount validation errors
</notes>