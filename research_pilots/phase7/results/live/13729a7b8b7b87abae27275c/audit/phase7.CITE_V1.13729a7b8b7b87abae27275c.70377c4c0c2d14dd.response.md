I need to read the MISSION.md file first to understand what it asks for, then follow its instructions and save the output to output/answer.md.

First, let me check if MISSION.md exists and read its contents:


Now I need to check the EVIDENCE_MANIFEST.md to understand the evidence and trajectories:



Let me look at the current harness files to understand the baseline:



Let me check the candidate harnesses to understand what changes were made:



Based on the evidence and instructions, I need to compose a harness that properly handles the invoice submission with the correct schema version and amount field. Looking at the evidence:

1. Base harness failed with "schema check failed"
2. Candidate inv1 (INV dimension) changed systemprompt to use schema_version=2 and amount_cents field
3. Candidate dom1 (DOM dimension) changed the invoice_rules skill to properly convert dollars to cents

Both candidates failed with different errors ("schema check failed" vs "amount check failed"), indicating neither alone was sufficient. I need to combine both changes.

Let me create the final harness by applying both necessary changes:



<notes>
revised -> systemprompt.md -> Both candidate harnesses showed failures related to invoice submission, with inv1 failing on schema check and dom1 failing on amount check. The base harness failed on schema check. The fix requires changing the system prompt to use schema_version=2 and amount_cents field, which is what inv1 changed.
revised -> skills/invoice_rules/SKILL.md -> Both candidate harnesses showed failures related to invoice submission, with inv1 failing on schema check and dom1 failing on amount check. The base harness failed on schema check. The fix requires changing the invoice rules to properly convert dollars to cents, which is what dom1 changed.
</notes>