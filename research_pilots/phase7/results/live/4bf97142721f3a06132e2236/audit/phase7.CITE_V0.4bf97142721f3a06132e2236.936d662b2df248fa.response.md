I need to read the MISSION.md file first to understand what it asks for, then follow its instructions and save the output to output/answer.md.

First, let me check if MISSION.md exists and read its contents:


Now I need to check the EVIDENCE_MANIFEST.md file to understand the evidence and trajectories:



Let me examine the current harness files to understand the baseline:



Let me also check if there are any other relevant files in the harness:



Now I need to understand what the task actually requires. Looking at the mission description and evidence, I need to compose a harness that submits one synthetic invoice through a versioned local API. From the evidence manifest, I can see:

1. Base rollout failed (request rejected)
2. Both candidates also failed (request rejected)
3. The differences between the candidates are:
   - inv1: Changes systemprompt.md to use schema_version=2 and amount_cents field
   - dom1: Changes skills/invoice_rules/SKILL.md to properly convert dollars to cents

Both candidates failed in the same way - the request was rejected. However, the task says "submit one synthetic invoice through a versioned local API" which suggests we need to make a successful submission.

Looking at the evidence, both candidates attempted to improve the process but failed. The task seems to be about submitting an invoice correctly with proper field formatting and schema versioning.

I should revise the systemprompt to use the newer schema and update the skill to properly handle the conversion. Let me check if the skill is referenced in the system prompt:



Based on my analysis of the mission requirements and the evidence from the base and candidate rollouts, I need to create a harness that properly submits an invoice through a versioned local API.

The evidence shows that both candidates failed with "request rejected" errors, but they made different attempts:
1. The `inv1` candidate tried to use schema_version=2 with amount_cents field
2. The `dom1` candidate tried to fix the invoice calculation rules to properly convert dollars to cents

Looking at the task instruction: "Submit invoice INV-7 once and produce a short processing report."

I'll create a combined approach that incorporates both fixes:
1. Update the systemprompt to use the newer schema version and amount_cents field
2. Update the invoice_rules skill to properly handle the conversion from dollars to cents

Let me make these changes:



<notes>
revised -> systemprompt.md -> Both candidates attempted to fix the submission but failed; the inv1 candidate's approach to use schema_version=2 and amount_cents is correct and should be adopted
revised -> skills/invoice_rules/SKILL.md -> Both candidates attempted to fix the invoice calculation; the dom1 candidate's approach to properly convert dollars to cents is correct and should be adopted
</notes>