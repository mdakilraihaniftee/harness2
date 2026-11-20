I'll read the MISSION.md file first to understand what's requested, then provide the requested output and save it to output/answer.md.



Now I'll check the evidence manifest to understand what rollouts and candidates we have:



Let me examine the current harness files to understand the structure:



Let me also check if there are any other relevant files in the harness:



Based on my analysis of the mission requirements and the evidence from the rollouts, I need to compose a final harness that addresses the issue of submitting invoices through a versioned local API. Looking at the evidence:

1. Both the base harness and both candidates failed with schema/amount check errors
2. The key differences are:
   - The DOM candidate modifies the invoice_rules skill to properly convert dollars to cents
   - The INV candidate updates the system prompt to use schema_version=2 and amount_cents field

Let me create the final harness by combining the best elements from both candidates while keeping the base structure.



<notes>
revised -> systemprompt.md -> failed in 2/1 base rollouts and both candidates, but the INV candidate showed the correct schema version and field name
revised -> skills/invoice_rules/SKILL.md -> failed in 2/1 base rollouts and both candidates, but the DOM candidate showed the correct amount calculation logic
</notes>