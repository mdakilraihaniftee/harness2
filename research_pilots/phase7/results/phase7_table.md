| model | experiment | condition | steps | n | valid | valid selections | all selections | utility=1 | invalid causes |
|---|---|---|---|---|---|---|---|---|---|
| qwen2.5-coder-7b-instruct | phase7-local-composer | CITE_V1 | 12 | 2 | 0 | {} | {'BASE_UNCHANGED': 2} | 0 | {'MODEL_PROTOCOL_FAILURE': 2} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7-local-composer | CITE_V1 | 12 | 8 | 2 | {'A_PLUS_B': 2} | {'BASE_UNCHANGED': 2, 'A_PLUS_B': 4, 'A_ONLY': 2} | 4 | {'MODEL_PROTOCOL_FAILURE': 3, 'STEP_BUDGET_EXHAUSTED': 3} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7-local-composer | PAVE_P0_K3 | 7 | 1 | 0 | {} | {'BASE_UNCHANGED': 1} | 1 | {'STEP_BUDGET_EXHAUSTED': 1} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7b-relaxed-steps | CITE_V0 | 24 | 2 | 2 | {'A_PLUS_B': 2} | {'A_PLUS_B': 2} | 2 | {} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7b-relaxed-steps | CITE_V1 | 24 | 5 | 4 | {'ANOTHER_VALID_REPAIR': 1, 'A_PLUS_B': 3} | {'BASE_UNCHANGED': 1, 'ANOTHER_VALID_REPAIR': 1, 'A_PLUS_B': 3} | 4 | {'MODEL_PROTOCOL_FAILURE': 1} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7b-relaxed-steps | CITE_V2 | 24 | 2 | 2 | {'A_PLUS_B': 2} | {'A_PLUS_B': 2} | 2 | {} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7b-relaxed-steps | PAVE_P0_K3 | 16 | 5 | 0 | {} | {'BASE_UNCHANGED': 5} | 5 | {'MODEL_PROTOCOL_FAILURE': 5} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7b-relaxed-steps | PAVE_P2_K3 | 16 | 2 | 2 | {'HARMFUL_RETRY_EDIT': 2} | {'HARMFUL_RETRY_EDIT': 2} | 0 | {} |
| qwen3-coder-30b-a3b-instruct-fp8 | phase7b-relaxed-steps | PAVE_P3_K3 | 16 | 2 | 1 | {'HARMFUL_RETRY_EDIT': 1} | {'BASE_UNCHANGED': 1, 'HARMFUL_RETRY_EDIT': 1} | 1 | {'MODEL_PROTOCOL_FAILURE': 1} |
