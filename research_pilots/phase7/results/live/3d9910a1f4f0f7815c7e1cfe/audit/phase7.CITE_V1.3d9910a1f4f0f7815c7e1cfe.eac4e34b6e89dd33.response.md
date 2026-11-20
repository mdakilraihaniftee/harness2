I need to read the MISSION.md file first to understand what it asks for, then follow its instructions and save the output to output/answer.md.

First, let me check if MISSION.md exists and read its contents:


Now I'll read the contents of MISSION.md to understand what it asks for:



Now I need to check the EVIDENCE_MANIFEST.md to understand the evidence and trajectories:



Now I need to examine the candidate harnesses to understand what changes were made:



Let me also check the inv1 candidate:



Let me also check the base harness to understand what we're working with:



Let me check if there's a skills/invoice_rules/SKILL.md in the base harness:



Based on my analysis of the mission requirements and the evidence from the base and candidate harnesses, I need to compose a final harness that addresses the task of submitting an invoice through a versioned local API.

Looking at the evidence:
1. Base harness: Fails with "schema check failed"
2. DOM candidate: Changes invoice_rules skill to properly calculate amount_cents but still fails with "schema check failed"
3. INV candidate: Changes systemprompt to use schema_version=2 and amount_cents but still fails with "amount check failed"

Both candidates have issues but address different aspects of the problem. The base has the wrong schema version and field name, while the DOM candidate has the right field but wrong calculation logic.

Let me compose a harness that combines the best elements from both candidates and make sure it follows all the rules:



Let me create a combined solution that addresses both issues:



Now I need to verify that the systemprompt.md references the skill correctly. Let me check if the skill is properly referenced in the system prompt:



Let me verify that the skill is properly named and referenced in the systemprompt. Based on the mission requirements, I need to make sure the skill is properly referenced in the systemprompt:



<notes>
revised -> systemprompt.md -> Both candidates showed failures but addressed different aspects: inv1 fixed schema version and field name, dom1 fixed calculation logic. Combined approach needed.
revised -> skills/invoice_rules/SKILL.md -> The DOM candidate had the correct calculation logic that was missing in base. Added the skill with proper amount calculation.
</notes>