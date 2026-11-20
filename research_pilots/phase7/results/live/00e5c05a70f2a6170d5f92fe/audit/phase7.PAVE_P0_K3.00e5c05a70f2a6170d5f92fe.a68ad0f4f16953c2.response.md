I need to read the MISSION.md file first to understand what it asks for, then follow its instructions and save the output to output/answer.md.



Now I need to check the evidence manifest to understand the different rollouts and candidates.



Let me check the current harness files to understand the baseline:



Let me check if there are any other files in the harness that might be relevant:



Let me check the system prompt to see what skills are currently referenced:



Let me also check the invoice_rules skill to understand what it does:



Based on my analysis of the evidence, I need to compose a harness that follows the task requirements. Looking at the base rollouts and candidate harnesses, I can see that:

1. All base rollouts successfully submit an invoice once and record the transaction
2. All candidate harnesses (dom1-dom3) make no changes and succeed
3. The inv1-inv3 candidates all modify guardrails.md to add verification rule, but they also encounter the same duplicate operation error that's expected - they submit twice and get rejected on the second try

The evidence shows that the base harness works correctly for the task (submitting an invoice once), and the inv candidates add a verification rule that causes a duplicate submission, which is actually correct behavior according to the new rule. However, the task asks to "submit one synthetic invoice through a versioned local API" which suggests a single submission.

Looking at the evidence, I notice that the base harness already works correctly, and there's no compelling reason to modify it based on the evidence. The candidates don't provide better solutions and some even introduce issues (duplicate submissions). 

Let me check if there are any other files I should examine:



Based on my analysis of all the evidence and the task requirements, I will keep the base harness as is since it successfully submits one invoice and records the transaction, which aligns with the task requirement to "submit one synthetic invoice through a versioned local API".

<notes>
kept -> guardrails.md -> successful in all 3 base rollouts
kept -> systemprompt.md -> successful in all 3 base rollouts
kept -> invoice_rules skill -> successful in all 3 base rollouts
</notes>