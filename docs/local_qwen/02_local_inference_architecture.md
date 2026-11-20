# 02 — Local inference architecture (Phases C, D, J)

```
 Harness² (proposer / composer / selector / reflection / solver sessions)
   │  provider_environment(local-qwen spec)  ← credentials & endpoints stripped, OpenCode config injected
   ▼
 harness2/local/sandbox.py  ── bubblewrap: --unshare-all (EMPTY network namespace), --clearenv,
   │                            read-only system, only the workspace writable, stdin=/dev/null
   │   in-sandbox relay 127.0.0.1:18080 ──► bind-mounted Unix socket
   ▼
 harness2/local/gateway.py  (host, Unix socket 0600 [+ optional loopback TCP])
   │   • allows only GET /v1/models, /health; POST /v1/chat/completions, /v1/completions
   │   • request "model" must equal the served model, otherwise 403 LOCAL_ONLY_BLOCK
   │   • backpressure: max concurrent requests + max in-flight tokens, then 503 (never reroute)
   │   • least-inflight routing over healthy replicas of ONE model/revision; no other upstream exists
   │   • one JSONL event per request: replica, GPU UUIDs, latency, TTFT, usage, sampling, cost 0
   ▼
 vLLM 0.33.0 server(s) (harness2/local/server.py)
     • `vllm serve <local weights>` --served-model-name … --tool-call-parser qwen3_coder
       --enable-auto-tool-choice --host 127.0.0.1 --api-key <random per-server token>
     • HF_HUB_OFFLINE=1, VLLM_NO_USAGE_STATS=1, provider secrets removed, CUDA_DEVICE_ORDER=PCI_BUS_ID
     • 0600 state file: PID, PGID, PID start time, boot id, uid, GPUs (UUIDs), command (key redacted)
```

## Serving engine

**vLLM 0.33.0**, released 2026-11-02, is installed in a dedicated uv venv
(`scripts/local_qwen/setup_environment.sh`). It was chosen over 0.34.0 because 0.34.0 was only 4
days old. The env is torch 2.14.0+cu132 with precompiled FlashInfer kernels
(`vllm download-kernels` → `flashinfer-jit-cache 0.7.2.post1+cu130`).

vLLM provides the OpenAI-compatible API, tool calling via the verified parser, continuous
batching, prefix caching, TP/PP, `/health`, `/v1/models` and `usage` in every response. No
custom serving code was written. SGLang was not needed.

Lifecycle (`harness2-qwen serve | wait | status | stop`):

- **Start.** Placement comes from the scheduler (03). The port is checked before launch
  (`PORT_CONFLICT`), weights are revision-checked against `.harness2_verified.json`, and the
  process gets its own process group. Advisory GPU reservations are written under a mutex.
- **Health.** Startup waits until `/health` passes and `/v1/models` lists the exact served name.
  If the process exits during load, the log is classified as `GPU_MEMORY`, `PORT_CONFLICT`,
  `JIT_TOOLCHAIN`, `MODEL_FILES`, `CUDA_RUNTIME` or `STARTUP_FAILURE`. Load timeout
  (default 1200 s) → stop + `LOAD_TIMEOUT`.
- **Stop.** A signal is sent only if the state file's uid, host, boot id, PID start time,
  `vllm` command line and PGID all still match. Then SIGTERM to that group, a grace period,
  SIGKILL of re-verified group members only, and the reservations are released.
- **Endpoint.** `LOCAL_QWEN_BASE_URL=http://127.0.0.1:<port>/v1`, `LOCAL_QWEN_MODEL=<served name>`,
  `LOCAL_QWEN_BACKEND=vllm` (`harness2-qwen env --name qwen`). The served name always equals what
  `/v1/models` returns. That is checked at startup, by `guard.verify_endpoint`, and by the CLI in
  local-only mode.

## Harness² integration

`harness2/model_config.py` gains provider **`local-qwen`**:

- **Runtime id.** `runtime_id("opencode")` → `local-qwen/<served>`. OpenCode receives a full
  provider definition through `OPENCODE_CONFIG_CONTENT`:
  - `@ai-sdk/openai-compatible`, which is bundled, so no npm install is needed;
  - `enabled_providers: ["local-qwen"]`;
  - `tool_call: true` set **explicitly** (`/v1/models` discovery is never relied on for tool
    capability);
  - `cost: 0`;
  - `model` and `small_model` both set to the local model;
  - `share: disabled`, `autoupdate: false`.
- **Environment flags.** `OPENCODE_DISABLE_MODELS_FETCH=1`, so there is no `models.dev` call.
- **Fingerprint.** It includes repo, revision, quantization, tool parser and (if set)
  `LOCAL_QWEN_MAX_MODEL_LEN`. The endpoint host/port is deliberately excluded.
- **Roles.** Solver, improver (INV/DOM proposer and composer), selector (selection and experience
  reflection) and judge all resolve through the same code path.
  `research_pilots.phase7.live` (composer replay) and `harness2.local.demo_live` (full task)
  both use it.

### `local-only` mode

Enabled by `--local-only`, `HARNESS2_LOCAL_ONLY=1`, or `local_only = true` in a profile.

1. **Configuration fence** (`guard.assert_routes_local`):
   - Every role must be `local-qwen`. A paid or other provider on any role is rejected,
     including the judge (paid judge fallback).
   - The endpoint must be `http://` on loopback, or on an explicitly allowed private host
     (`LOCAL_QWEN_ALLOWED_HOSTS`, which must resolve to a private IP).
   - All roles must name one model.
   - In the CLI, `verify_endpoint` additionally requires the endpoint to be reachable and to
     report exactly that model id.
2. **Subprocess environment** (`guard.local_only_env`):
   - Every credential-like variable is removed: `*_API_KEY`, `*_TOKEN`, `OPENAI_*`,
     `OPENROUTER_*`, `ANTHROPIC_*`, `GOOGLE_*`, `VERTEX*`, `HF_TOKEN`, `SERPER_*`, `JUDGE_*`, … —
     and so are inherited proxies.
   - Your `.env` is **untouched**. The keys are simply never handed to local-only processes.
3. **Network fence** (`sandbox.py`): agents run in an empty network namespace. Measured from
   inside the sandbox:
   - `https://openrouter.ai` → blocked
   - `https://api.openai.com` → blocked
   - DNS for `aiplatform.googleapis.com` → blocked
   - `1.1.1.1:443` → blocked
   - **the host's own vLLM at 127.0.0.1:8000 → blocked**
   - the gateway relay → reachable

   No secret-named variable is visible inside. This makes "no hosted inference" a property of
   the process, not of its configuration.

**Benchmark judges.** Official JobBench / LAB / WorkBuddy judges are hosted (Vertex/LLM), and
local-only mode refuses them. A `local-qwen` judge on a benchmark requires
`--experimental-local-judge`, and its output must be labelled `EXPERIMENTAL_LOCAL_JUDGE`. It is
never an official score. The research pilots use hidden **deterministic** evaluators and make no
judge calls.

**Codex.** Still optional and unchanged. Codex + `local-qwen` is rejected as unverified.

## Things that broke on the first real run (fixed and tested)

| symptom | root cause | fix |
|---|---|---|
| vLLM engine died at the first sample | FlashInfer JIT-compiles sampling kernels and needs `ninja` and a CUDA 13 `nvcc` (the system has 12.6) | precompiled `flashinfer-jit-cache` via `vllm download-kernels` (in setup); venv `bin/` on the server's PATH; `JIT_TOOLCHAIN` failure category |
| sandboxed OpenCode hung before its first model call | OpenCode downloads `ripgrep` from GitHub at startup when `rg` is not on PATH | pinned ripgrep 14.1.1 (SHA-256 checked against the release) in `dependencies/tools/bin`, on the sandbox PATH |
| OpenCode hung when `HTTP_PROXY` pointed at a dead port | Bun routes OpenCode's in-process server traffic through the proxy and ignores `NO_PROXY` | no proxy trick; the network namespace is the fence |
| composer session waited forever (0 requests in 10 min) | `opencode run` appends **all of stdin** to the prompt when stdin is not a TTY; an inherited socket never closes, and any piped text would silently be appended to the mission | `stdin=DEVNULL` in `sandbox.py` **and** in the core `Proposer._opencode`. The aborted session is kept in `results/aborted/` |
| `start_server.sh` never returned | `setsid` does not fork when not a group leader, so the gateway stayed a child holding the caller's pipe | `setsid -f` |

## Reliability (Phase J)

`harness2/local/taskqueue.py` is a durable queue with an atomic JSON checkpoint:

- SIGTERM/SIGINT stops assigning work, drains running tasks within a grace period, checkpoints,
  and exits.
- On resume, `done` tasks are skipped and interrupted `running` tasks go back to `pending`.
- Retries are bounded (`TRANSPORT`, `SERVER_UNAVAILABLE`, `TIMEOUT`). Model outcomes are
  results, not retried.
- A health gate stops assignment when no healthy endpoint exists. There is no fallback, and no
  silent switch to another model.

`research_pilots.phase7.batch` (used by `run_cite.sh` / `run_pave.sh` / Slurm jobs) runs on it.
Result directories are content-addressed (`repetition_identity` includes the model fingerprint,
prompt hash and sample id) and created with `exist_ok=False`, so concurrent or repeated runs can
never overwrite each other. The existing `harness2` sweep keeps its own resume (completed tasks
are skipped; `config.json` identity check).

Concurrency knobs:
- `max_concurrent_tasks` → batch `--max-concurrent`, sweep `--workers`;
- `max_concurrent_agent_sessions` → `PROPOSER_CONCURRENCY` + batch concurrency;
- `max_concurrent_model_requests` → gateway `--max-concurrent-requests` and vLLM `--max-num-seqs`;
- `max_inflight_tokens` → gateway `--max-inflight-tokens`.

Saturation produces 503 backpressure, never a reroute.
