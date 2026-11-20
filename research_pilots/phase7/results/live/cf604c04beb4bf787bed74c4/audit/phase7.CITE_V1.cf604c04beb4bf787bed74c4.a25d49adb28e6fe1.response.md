I need to read the MISSION.md file first to understand what it asks for, then follow its instructions and save the output to output/answer.md.

First, let me check if MISSION.md exists and read its contents.


Now I'll read the contents of MISSION.md to understand what it asks for.



Now I need to check the EVIDENCE_MANIFEST.md to understand the evidence and trajectories mentioned in the mission.



Let me examine the base harness and candidate harnesses to understand what needs to be done.



Now I need to look at the current harness to understand the structure.



Let me read the current systemprompt.md to understand the baseline:



Looking at the evidence, I need to compose a harness that properly handles submitting invoices with the correct schema version and amount format. Both candidate harnesses had failures, but they addressed different aspects of the problem:

1. The DOM candidate (`dom1`) fixed the invoice calculation rules to properly convert dollars to cents
2. The INV candidate (`inv1`) updated the system prompt to use schema version 2 and amount_cents field

Both candidates failed because they didn't fully solve the problem. Looking closely at the manifest, I need to merge the approaches to create a proper solution. The base and both candidates failed with "schema check failed" or "amount check failed" - meaning they didn't produce a valid invoice submission.

Based on the evidence and requirements, I should revise both the system prompt and the invoice rules skill to properly submit an invoice with the required schema version 2 and amount_cents field.



<notes>
revised -> systemprompt.md -> failed in 1/1 base rollout and 2/2 candidates with different error messages
revised -> skills/invoice_rules/SKILL.md -> failed in 1/1 base rollout and 2/2 candidates with different error messages
</notes>