I need to read the MISSION.md file first to understand what it asks for, then provide the requested output and save it to output/answer.md.

First, let me check if MISSION.md exists and read its contents:


Now I need to read the EVIDENCE_MANIFEST.md to understand the evidence and rollouts:



Let me examine the current harness files to understand the baseline:



Let me check the base rollout to understand what went wrong:



Let me check the dom1 rollout to see what happened there:



Let me check the inv1 rollout to see what happened there:



Based on my analysis of the mission and evidence, I need to compose a harness that properly handles submitting an invoice through a versioned local API. Looking at the evidence, both candidate approaches (dom1 and inv1) failed with schema and amount check errors respectively, but both were trying to address different aspects of the problem.

The base harness fails because it's using the legacy schema and doesn't properly calculate the amount. The dom1 candidate improves the calculation but still fails schema validation. The inv1 candidate updates the schema but fails on amount validation. 

Looking at the instructions, I need to merge the best elements from both candidates while ensuring the invoice submission follows the correct schema and calculation rules.

Let me check if there are any additional files I should examine:



Based on my analysis of the evidence and mission requirements, I need to create a harness that properly handles invoice submission with the correct schema version and amount calculation.

Looking at the evidence:
- Base harness fails with schema check failed
- dom1 candidate (DOM-focused) modifies calculation but still fails schema check
- inv1 candidate (INV-focused) updates schema but fails amount check

The solution is to combine the best elements from both candidates:
1. Use schema_version=2 with amount_cents field (from inv1)
2. Properly calculate amount_cents by multiplying dollars by 100 and rounding to integer (from dom1)

Let me revise the systemprompt.md and skills/invoice_rules/SKILL.md files to create a working harness:



<notes>
revised -> systemprompt.md -> failed in 1/1 base rollout and 2/2 candidates with different error types, suggesting the issue is with the schema version and amount calculation which both candidates attempt to fix
revised -> skills/invoice_rules/SKILL.md -> failed in 1/1 base rollout and 2/2 candidates with different error types, suggesting the issue is with the amount calculation which the dom1 candidate correctly identifies but the inv1 candidate doesn't address
</notes>