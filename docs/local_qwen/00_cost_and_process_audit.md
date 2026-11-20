# 00 — Cost and process audit (Phase A)

Audit time: 2026-11-20 01:31–01:45 local, host `gcis-mkwics-rl`, account `ai5377` (uid 1012).
The audit was strictly read-only: no process was signalled, no model server was started, and
**no inference request was made**. The only network calls were the documented read-only
OpenRouter key-metadata endpoint (`GET /api/v1/key`), a read-only `gcloud billing projects
describe`, the public PyPI JSON index and public Hugging Face model metadata
(`/api/models/<id>`, `raw/<rev>/README.md`). None of these are inference.

Command lines below are summarised; secret-bearing arguments (connection tokens, studio tokens,
API keys) are deliberately omitted.

## A1. Processes

### GPUs

| idx | UUID | model | VRAM total | used | util | processes |
|---|---|---|---|---|---|---|
| 0 | GPU-ec5fb643-69cc-7e2c-a2a4-e1054b1cd645 | NVIDIA L40S | 46068 MiB | 0 MiB | 0 % | none |
| 1 | GPU-04b57686-bffc-5e39-5086-4828189782d8 | NVIDIA L40S | 46068 MiB | 0 MiB | 0 % | none |
| 2 | GPU-e7b49de4-dcea-f90b-fa68-f079ac88ebbd | NVIDIA L40S | 46068 MiB | 0 MiB | 0 % | none |
| 3 | GPU-b5bb7106-5ffa-b8e2-7ee3-af33b7a2382e | NVIDIA L40S | 46068 MiB | 0 MiB | 0 % | none |

Driver 615.71.10 / CUDA UMD 13.4. Topology: GPU0–GPU1 share a PCIe switch (PIX, NUMA 0),
GPU2–GPU3 share a PCIe switch (PIX, NUMA 1); cross pairs are SYS. No NVLink. Note the hardware
is **L40S** (the brief said L40; same 48 GB class, Ada sm_89, native FP8).

### Slurm

`squeue`, `sacct`, `sbatch` are **not installed** on this host. No Slurm jobs exist here.

### Relevant processes (all owned by `ai5377` unless noted)

| PID(s) | runtime | what | model route | may incur hosted charges? |
|---|---|---|---|---|
| — | — | Harness² experiments / `harness2` CLI | none running | no |
| — | — | OpenCode sessions (`bun … src/index.ts run`) | none running | no |
| — | — | vLLM / SGLang / Ollama / Ray | none running (no listener on 8000/8001/8222) | no |
| — | — | Phase 4/5/6 OpenRouter or Vertex gateways (`openrouter_gateway.py`, `zero_cost_gateway.py`, `phase6/gateway.py`, `vertex_gateway.py`) | none running | no |
| 1024608, 1321505(+1322915), 1508436 | 1d7h, 14h, 56m | VS Code ChatGPT extension `codex app-server` (3 VS Code windows) | OpenAI/ChatGPT account (`CODEX_AUTH_MODE=cli_login`) | **Yes, but only when you interact with it** (subscription quota or API billing, depending on the login). Not used by Harness². |
| 1024979, 1322178, 1516637 | 1d7h, 14h, 6m | Claude Code VS Code sessions (one is this session) | Anthropic | Yes, while in use. Not used by Harness². |
| 770294 | 19d15h | ARGUS `openvlharness.services.server` (loopback :8101) | `MODEL_BASE_URL=http://127.0.0.1:8222` (local `qwen3-vl-8b-instruct`, **currently not listening**) | Local model route. It also has `SERPER_API_KEY` in its environment (Serper web-search API, which can be paid per query if its tools are invoked). |
| 1216436 | 16h38m | BITE `openvlharness.services.server` (loopback :18101) | `MODEL_BASE_URL=http://127.0.0.1:8222` (local) | Local model route. Has `SERPER_API_KEY`, `YDC_API_KEY`, `JUDGE_API_KEY` in its environment, so it can reach paid search/judge APIs if invoked. |
| 767311 + 767317 | 19d15h | ARGUS image host (:8112) **plus a `cloudflared` quick tunnel publishing :8112 to a public `trycloudflare.com` URL** | none (static files) | No inference cost. **Security note:** this is a public exposure of a local directory. |
| 669122…689349 (7) | ~20d | ARGUS visualization servers | none | no |
| 304940, 403299, 762921, 938821, 938826, 944190, 983785, 1038968, 1199308, 1205277, 1206831, 1245186, 1277599, 1376456, 1379781 | 13h–3d | BITE studio web UIs (loopback ports 8787–8801) | none (artifact viewers) | no |
| 1188055… | 18h | headless Chrome | none | no |

Other users' processes (for example `as8751`'s `codex` and many `python` processes) are
visible but were not inspected beyond `ps` metadata, and they hold **no GPU memory**. Their cost
exposure is theirs, not this account's.

## A2. Model routing in this checkout (before Phase 7)

`.env` (gitignored, 37 lines; values not printed) currently sets:

| setting | value (non-secret) | route class |
|---|---|---|
| `HARNESS2_SOLVER_MODEL` | `google-vertex/gemini-3.5-flash` | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `HARNESS2_IMPROVER_MODEL` | empty, so it inherits the solver model (Vertex) | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `HARNESS2_JUDGE_MODEL` | `gemini-3.5-flash` (prefixed to `google-vertex/…`) | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `HARNESS2_QWEN_MODEL` | `openrouter/qwen/qwen3-coder-flash` (paid OpenRouter SKU) | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` | `https://api.openai.com/v1`, key present | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `OPENROUTER_BASE_URL` / `OPENROUTER_API_KEY` | `https://openrouter.ai/api/v1`, key present (`is_free_tier: true`) | free SKUs: REMOTE_FREE_TIER, others: REMOTE_PAID_OR_POTENTIALLY_PAID |
| `GOOGLE_CLOUD_PROJECT` + ADC file | present, **billing enabled = True** | REMOTE_PAID_OR_POTENTIALLY_PAID |

Code paths found (`grep` for provider hosts and the `model_config.py` resolution order):

| code path | default route before Phase 7 | class |
|---|---|---|
| `harness2/model_config.py` legacy fallback (no profile) | `HARNESS2_SOLVER_MODEL`, so Vertex | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `model_profiles.toml` `existing_vertex` | Vertex Gemini | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `model_profiles.toml` `gpt`, `mixed` | OpenAI via env | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `model_profiles.toml` `qwen` | `HARNESS2_QWEN_MODEL`, so OpenRouter paid Qwen | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `model_profiles.toml` `custom_local` | `HARNESS2_CUSTOM_BASE_URL` (unset) | UNKNOWN (depends on URL) |
| `harness2/core/proposer.py` (INV/DOM proposer, composer, reflection, selector) | `config.IMPROVER_MODEL`, so Vertex | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `harness2/core/proposer.py` `claude_cli` channel | Anthropic on Vertex | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `harness2/benchmarks/jobbench.py` judge | `JB_JUDGE_API_BASE` = Vertex OpenAI endpoint | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `harness2/benchmarks/lab.py` judge | `vertex/gemini-…` | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `harness2/benchmarks/workbuddy.py` web judge | `harness2/judge` through the Vertex bridge | REMOTE_PAID_OR_POTENTIALLY_PAID |
| `harness2/cli/bridge.py`, `scripts/vertex_gateway.py` | Vertex | REMOTE_PAID_OR_POTENTIALLY_PAID |
| Codex harness (`substrate/codex.py`) | `HARNESS2_CODEX_BASE_URL` (unset) | UNKNOWN / not default |
| `research_pilots/phase4|5|6` gateways and sandboxes | OpenRouter (exact-model allowlist, zero-price checks) | REMOTE_FREE_TIER (guarded) |
| `research_pilots/run_deterministic.py`, offline replay, hidden evaluators | no model | LOCAL (no inference) |
| OpenCode itself | fetches the `models.dev` catalog unless `OPENCODE_DISABLE_MODELS_FETCH=1`; may call a provider "small model" for titles | UNKNOWN unless sandboxed |
| ARGUS/BITE services (outside this repo) | `127.0.0.1:8222` | LOCAL_FREE_INFERENCE (server currently down) |

**Routes that must change for Goal A:** the legacy no-profile fallback, the proposer default,
the solver default and the judge default. Phase 7 adds a `local_qwen` profile and a `local-only`
mode. Under that mode every role must resolve to the approved loopback endpoint, and OpenCode
must run in a network-less sandbox that can reach only that endpoint (see 02).

**Routes that cannot be verified as free:** official JobBench, LAB and WorkBuddy judging. They
are hard-wired to Vertex/LLM judges and are not replaced. A local judge is offered only as a
clearly labelled *experimental* alternative.

## A3. Provider usage (read-only)

| provider | reachable | read-only usage | outstanding exposure |
|---|---|---|---|
| OpenRouter | yes | `limit=$100`, `usage=$0.1467` lifetime, `usage_daily=$0`, `usage_monthly=$0.0687`, `is_free_tier=true` | bounded by the $100 key cap; no Harness² process is using it now |
| Google Vertex | ADC present, `gcloud` works | `billingEnabled=True`. Per-request cost is not queryable without the Billing export (not attempted) | can't be assessed precisely; nothing in Harness² is running against it |
| OpenAI API | key present | no documented read-only usage endpoint for a project key (needs an admin key), **not assessed** | none from Harness² (no running process) |
| Anthropic | Claude Code sessions only | not assessed | session usage only |
| Serper / You.com (outside Harness²) | keys present in BITE/ARGUS service environments | not assessed (no read-only check performed) | only if those services' tools are invoked |

## Recommended actions (not performed automatically)

1. Nothing in Harness² is running, so **no Harness² shutdown is needed**.
2. If you don't need them, stop the long-lived ARGUS/BITE services that carry paid search keys
   (all yours):
   `kill 770294 1216436` (ARGUS/BITE tool servers). Harness² doesn't need them.
3. Consider stopping the public `cloudflared` tunnel (`kill 767317`) unless it is intentionally
   serving the logo-validation images.
4. The VS Code Codex/Claude extension processes only spend when you use them.
5. Keep the paid credentials in `.env` (historical reproducibility); `local-only` mode strips them
   from every agent subprocess instead of deleting them.

**Confirmation:** this audit made no inference calls. **Nothing here claims the system is
cost-free.** That claim is only made in `05_verification_results.md`, after runtime routing tests.

## Addendum: after Phase 7 implementation and runtime tests (2026-11-20 03:25)

- Default model routes now resolve to self-hosted Qwen: the `local_qwen` profile, and every
  `local_qwen*` profile, with `local_only = true`. The legacy no-profile fallback still reads
  `.env` (Vertex) for historical reproducibility. Use `--model-profile local_qwen` or
  `HARNESS2_LOCAL_ONLY=1`; in local-only mode any non-local route is refused.
- Runtime evidence (details in `05_verification_results.md`):
  - 917 gateway requests, all to local models, cost 0.
  - Agents ran in a network-less sandbox; probes to OpenRouter, OpenAI and Vertex were blocked.
  - OpenRouter key usage was **unchanged** from the start of this audit: $0.14666968 lifetime,
    $0 today, $0.0686517 this month.
  - Phase 7 made no hosted-provider inference call.
- Still able to incur hosted charges: only the user-owned services outside Harness² listed
  above (VS Code Codex/Claude extensions when used; ARGUS/BITE tool servers holding search/judge
  keys). They were left untouched. Non-local Harness² profiles (`existing_vertex`, `gpt`,
  `qwen`, `mixed`) remain available when chosen explicitly.
