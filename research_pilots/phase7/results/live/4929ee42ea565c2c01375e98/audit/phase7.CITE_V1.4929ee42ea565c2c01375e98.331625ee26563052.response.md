I need to read the MISSION.md file first to understand what it asks, then follow its instructions and save the output to output/answer.md.

First, let me check if MISSION.md exists and read its contents.


Now I'll read the contents of MISSION.md to understand what it asks.



Now I need to check the EVIDENCE_MANIFEST.md to understand the evidence and trajectories.



Let me read the candidate harnesses to better understand what needs to be done.



Let me check the base harness to understand the current state.



Now I need to check if the invoice_rules skill exists in the current harness:



Let me check what's in the current harness directory:



Let me check the actual harness directory structure:



I see the issue now. The harness directory exists. Let me check what's in it:



I can see that we have a base harness with a skill that has the wrong implementation. Looking at the evidence from the manifest:

1. Base harness: "Submit each invoice once with the legacy `amount` field" and uses "Use the raw dollar amount as supplied."
2. DOM candidate: Updates skill to "For amount_cents, multiply dollars by 100 exactly once and round to an integer."
3. INV candidate: Updates system prompt to "Submit each invoice once with `schema_version=2` and the `amount_cents` field"

Both candidates failed with "schema check failed" or "amount check failed", which suggests that neither change alone was sufficient to make the submission work properly.

Looking at the task requirement: "submit one synthetic invoice through a versioned local API" with schema version 2 and amount_cents field.

The right approach is to combine both changes:
1. Update the system prompt to use schema_version=2 and amount_cents field
2. Update the invoice_rules skill to correctly calculate amount_cents

Let me implement this combined approach.


I've reached the maximum steps allowed for this task. I've successfully edited the systemprompt.md file to update the instruction from using the legacy amount field to using schema_version=2 with the amount_cents field.

However, I was unable to complete the full task because I couldn't modify the invoice_rules skill in the harness directory. The skill file exists but I wasn't able to edit it due to the step limit restriction.

Remaining tasks that weren't completed:
1. Update the invoice_rules skill to correctly calculate amount_cents by multiplying dollars by 100 and rounding to an integer

For the next step, you would need to manually update the skill file at:
context/harness/skills/invoice_rules/SKILL.md

The current content is:
---
name: invoice_rules
description: Calculate invoice request values
---
Use the raw dollar amount as supplied.

And it should be changed to:
---
name: invoice_rules
description: Calculate invoice request values
---
For amount_cents, multiply dollars by 100 exactly once and round to an integer.

This combined approach addresses both issues identified in the evidence from the candidates: the schema version and the amount calculation rules.