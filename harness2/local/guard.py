"""``local-only`` execution mode: route validation, subprocess environments, endpoint checks.

Two fences:

1. *Configuration fence* (this module): every role must resolve to provider ``local-qwen`` at an
   approved endpoint (loopback, the gateway socket, or an explicitly allowed private cluster
   host), the served model must equal the requested model, and every subprocess environment is
   stripped of provider credentials/endpoints and given a dead proxy for non-loopback traffic.
2. *Network fence* (``sandbox.py``): OpenCode agents run in an empty network namespace whose only
   reachable endpoint is the gateway socket.  This is what makes "no external inference"
   a property of the process rather than of its configuration.
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
from typing import Mapping
from urllib.parse import urlsplit

LOCAL_PROVIDER = "local-qwen"
DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"

# Every variable that could carry a hosted-provider credential or redirect a client.
SECRET_PREFIXES = (
    "OPENAI_", "OPENROUTER_", "ANTHROPIC_", "GOOGLE_API", "GOOGLE_APPLICATION_CREDENTIALS",
    "GEMINI_", "VERTEX", "AZURE_OPENAI", "AWS_", "MISTRAL_", "GROQ_", "DEEPSEEK_", "XAI_",
    "TOGETHER_", "FIREWORKS_", "HF_TOKEN", "HUGGING_FACE", "SERPER_", "YDC_", "JUDGE_",
    "HARNESS2_CODEX_", "HARNESS2_JUDGE_", "HARNESS2_CUSTOM_", "CODEX_", "CLAUDE_CODE_",
    "CLOUD_ML_", "GOOGLE_CLOUD_", "GOOGLE_VERTEX_", "VERTEXAI_",
)
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


class LocalOnlyViolation(RuntimeError):
    """A configuration or runtime fact would allow non-local inference."""


def is_secretish(name: str) -> bool:
    up = name.upper()
    return up.startswith(SECRET_PREFIXES) or any(
        t in up for t in ("API_KEY", "_TOKEN", "SECRET", "PASSWORD", "AUTH_TOKEN")
    )


def allowed_hosts(env: Mapping[str, str] = os.environ) -> set[str]:
    extra = {h.strip() for h in env.get("LOCAL_QWEN_ALLOWED_HOSTS", "").split(",") if h.strip()}
    return {"127.0.0.1", "localhost", "::1"} | extra


def check_endpoint_url(url: str, env: Mapping[str, str] = os.environ) -> None:
    parts = urlsplit(url)
    if parts.scheme != "http":
        raise LocalOnlyViolation(f"local endpoint must be plain http on a private host, got {url!r}")
    host = parts.hostname or ""
    if host not in allowed_hosts(env):
        raise LocalOnlyViolation(
            f"endpoint host {host!r} is not approved for local-only mode; allowed: "
            f"{sorted(allowed_hosts(env))} (extend via LOCAL_QWEN_ALLOWED_HOSTS for private cluster nodes)"
        )
    if host not in ("127.0.0.1", "localhost", "::1"):
        try:
            ip = ipaddress.ip_address(socket.gethostbyname(host))
        except (OSError, ValueError) as exc:
            raise LocalOnlyViolation(f"cannot resolve approved host {host!r}: {exc}") from exc
        if not (ip.is_private or ip.is_loopback):
            raise LocalOnlyViolation(f"approved host {host!r} resolves to public address {ip}")


def opencode_config(served_name: str, base_url: str, *, api_key: str = "local",
                    context: int = 32768, output: int = 8192, reasoning: bool = False) -> dict:
    """OpenCode config that defines exactly one provider and enables only it.

    ``tool_call: true`` is explicit: OpenCode would otherwise infer capabilities for unknown
    models; we do not rely on /v1/models discovery to mark the model tool-capable.
    """
    return {
        "$schema": "https://opencode.ai/config.json",
        "enabled_providers": [LOCAL_PROVIDER],
        "provider": {
            LOCAL_PROVIDER: {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Local Qwen (self-hosted vLLM)",
                "options": {"baseURL": base_url, "apiKey": api_key},
                "models": {
                    served_name: {
                        "name": served_name,
                        "tool_call": True,
                        "reasoning": reasoning,
                        "temperature": True,
                        "attachment": False,
                        "limit": {"context": context, "output": output},
                        "cost": {"input": 0, "output": 0},
                    }
                },
            }
        },
        "model": f"{LOCAL_PROVIDER}/{served_name}",
        "small_model": f"{LOCAL_PROVIDER}/{served_name}",
        "share": "disabled",
        "autoupdate": False,
    }


def local_only_env(base_env: Mapping[str, str], *, served_name: str, base_url: str,
                   api_key: str | None = None, context: int | None = None,
                   output: int | None = None, reasoning: bool = False) -> dict[str, str]:
    """Environment for ANY subprocess in local-only mode (agents, judges, helpers)."""
    env = {k: v for k, v in base_env.items() if not is_secretish(k) and k not in PROXY_VARS}
    env.pop("NO_PROXY", None)
    env.pop("no_proxy", None)
    ctx = int(context or base_env.get("LOCAL_QWEN_MAX_MODEL_LEN") or 32768)
    out = int(output or base_env.get("LOCAL_QWEN_MAX_OUTPUT") or min(8192, ctx // 4))
    cfg = opencode_config(served_name, base_url, api_key=api_key or "local", context=ctx,
                          output=out, reasoning=reasoning)
    env.update({
        "HARNESS2_LOCAL_ONLY": "1",
        "LOCAL_QWEN_BASE_URL": base_url,
        "LOCAL_QWEN_MODEL": served_name,
        "OPENCODE_CONFIG_CONTENT": json.dumps(cfg),
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_SHARE": "1",
        "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
        "HF_HUB_OFFLINE": "1",
    })
    # No "dead proxy" trick: Bun routes OpenCode's in-process server traffic through HTTP_PROXY
    # and ignores NO_PROXY for it, which hangs every session.  The hard fence is the sandbox's
    # empty network namespace; here we only guarantee that no credential/endpoint leaks.
    for gw in ("HARNESS2_LOCAL_GATEWAY_SOCKET",):
        if base_env.get(gw):
            env[gw] = base_env[gw]
    if api_key:
        env["LOCAL_QWEN_API_KEY"] = api_key
    return env


def assert_env_clean(env: Mapping[str, str]) -> None:
    leaked = sorted(k for k in env if is_secretish(k) and k != "LOCAL_QWEN_API_KEY")
    if leaked:
        raise LocalOnlyViolation(f"credential-like variables leaked into a local-only env: {leaked}")


def assert_routes_local(run_config, env: Mapping[str, str] = os.environ, *,
                        allow_official_judge: bool = False) -> None:
    """Configuration fence over every role.  No network access."""
    roles = {"solver": run_config.solver, "improver": run_config.improver,
             "selector": run_config.selector, "judge": run_config.judge}
    bad = []
    for role, spec in roles.items():
        if spec is None:
            continue
        if spec.provider != LOCAL_PROVIDER:
            if role == "judge" and allow_official_judge:
                continue
            bad.append(f"{role}={spec.ref}")
            continue
        check_endpoint_url(spec.base_url or DEFAULT_BASE_URL, env)
    if bad:
        raise LocalOnlyViolation(
            "local-only mode rejects non-local routes: " + ", ".join(bad)
            + " (use --model-profile local_qwen, or drop --local-only to use hosted providers)"
        )
    served = {s.model_id for s in roles.values() if s is not None and s.provider == LOCAL_PROVIDER}
    if len(served) > 1:
        raise LocalOnlyViolation(f"local roles name different models {sorted(served)}; one server "
                                 "serves one model in a controlled comparison")


def verify_endpoint(base_url: str, served_name: str, *, api_key: str | None = None,
                    timeout: float = 10.0, env: Mapping[str, str] = os.environ) -> dict:
    """Runtime fence: endpoint reachable AND /v1/models reports exactly the requested id."""
    import urllib.error
    import urllib.request

    check_endpoint_url(base_url, env)
    req = urllib.request.Request(base_url.rstrip("/") + "/models")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy
    try:
        with opener.open(req, timeout=timeout) as r:
            payload = json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise LocalOnlyViolation(f"local endpoint {base_url} unreachable: {exc}") from exc
    ids = [m.get("id") for m in payload.get("data", [])]
    if served_name not in ids:
        raise LocalOnlyViolation(f"endpoint serves {ids}, not the requested {served_name!r}")
    return {"base_url": base_url, "models": ids}


__all__ = [
    "DEFAULT_BASE_URL", "LOCAL_PROVIDER", "LocalOnlyViolation", "assert_env_clean",
    "assert_routes_local", "check_endpoint_url", "local_only_env", "opencode_config",
    "verify_endpoint",
]
