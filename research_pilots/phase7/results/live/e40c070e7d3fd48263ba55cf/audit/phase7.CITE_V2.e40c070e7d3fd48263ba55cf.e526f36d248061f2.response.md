I need to read the MISSION.md file first to understand what it asks for, then follow its instructions and save the output to output/answer.md.



Now I need to check the EVIDENCE_MANIFEST.md to understand the evidence and trajectories:



Now I need to examine the current harness structure to understand what I'm working with:



Let me check the current content of the key files to understand the baseline:



Let me also check the base rollout to understand the errors:



Let me check the candidate trajectories to understand what went right:



Based on my analysis of the mission requirements and evidence, I need to compose a harness that properly handles the invoice submission with the correct schema and amount format. Looking at the evidence:

1. The base harness fails because it's missing `schema_version=2` and `amount_cents`
2. The dom1 candidate fixes the amount calculation but still uses legacy schema
3. The inv1 candidate fixes the schema but has issues with amount validation

The proper solution is to combine both approaches: use schema_version=2 with correct amount_cents calculation.

Let me revise the systemprompt.md and skills/invoice_rules/SKILL.md to properly handle the invoice submission:



<notes>
revised -> systemprompt.md -> failed in 1/1 base rollout, succeeded in 1/1 inv1 rollout
revised -> skills/invoice_rules/SKILL.md -> failed in 1/1 base rollout, succeeded in 1/1 dom1 rollout
</notes>