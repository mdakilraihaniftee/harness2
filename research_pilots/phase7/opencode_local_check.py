"""Level-2/3 integration: OpenCode, in the network-less sandbox, repairs a file using local Qwen.

Proves (a) OpenCode really calls the local model (gateway events carry the served model id),
(b) tool calls and file edits happen (trace + file content + passing test), and (c) the agent
sandbox cannot reach the internet or the host's loopback services.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from harness2 import config
from harness2.local.guard import assert_env_clean
from harness2.model_config import provider_environment, resolve_run_model_config

from . import REPO_ROOT, RESULTS

SANDBOX = REPO_ROOT / "harness2" / "local" / "sandbox.py"
CALC = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"
TEST = ("from calc import add, mul\n"
        "assert add(2, 3) == 5, add(2, 3)\nassert mul(4, 5) == 20\nprint('ALL TESTS PASS')\n")


def gateway_events(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def sandbox_probe(socket_path: str, env: dict) -> dict:
    """Run network probes INSIDE the same sandbox the agent uses."""
    ws = Path(tempfile.mkdtemp(prefix="h2q-probe-"))
    probe = ws / "probe.py"
    probe.write_text(
        "import json, socket, urllib.request\n"
        "out = {}\n"
        "def t(name, fn):\n"
        "    try:\n        fn(); out[name] = 'REACHABLE'\n"
        "    except Exception as e:\n        out[name] = 'blocked: ' + type(e).__name__\n"
        "t('openrouter_https', lambda: urllib.request.urlopen('https://openrouter.ai/api/v1/models', timeout=5))\n"
        "t('openai_https', lambda: urllib.request.urlopen('https://api.openai.com/v1/models', timeout=5))\n"
        "t('vertex_dns', lambda: socket.getaddrinfo('aiplatform.googleapis.com', 443))\n"
        "t('host_vllm_8000', lambda: socket.create_connection(('127.0.0.1', 8000), timeout=3))\n"
        "t('public_ip_1_1_1_1', lambda: socket.create_connection(('1.1.1.1', 443), timeout=3))\n"
        "def gw():\n"
        "    r = urllib.request.urlopen('http://127.0.0.1:18080/v1/models', timeout=10); out['gateway_models'] = json.loads(r.read())['data'][0]['id']\n"
        "t('gateway_relay', gw)\n"
        "import os; out['secret_env'] = sorted(k for k in os.environ if any(s in k for s in ('KEY','TOKEN','SECRET')))\n"
        "print(json.dumps(out))\n")
    py = str(REPO_ROOT / ".venv" / "bin" / "python")
    p = subprocess.run([str(SANDBOX), "--workspace", str(ws), "--", py, "-I", str(probe)],
                       env=env, capture_output=True, text=True, timeout=120)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": p.stderr[-500:], "rc": p.returncode}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", default="local_qwen")
    ap.add_argument("--gateway-socket", default=os.environ.get("HARNESS2_LOCAL_GATEWAY_SOCKET"))
    ap.add_argument("--gateway-events", type=Path, required=True)
    ap.add_argument("--steps", type=int, default=15)
    ap.add_argument("--report", type=Path, default=RESULTS / "opencode_local_check.json")
    a = ap.parse_args(argv)
    if not a.gateway_socket:
        ap.error("--gateway-socket (or HARNESS2_LOCAL_GATEWAY_SOCKET) is required")
    os.environ["HARNESS2_LOCAL_GATEWAY_SOCKET"] = a.gateway_socket
    models = resolve_run_model_config(profile=a.profile, local_only=True)
    spec = models.solver
    env = provider_environment(spec, os.environ)
    assert_env_clean(env)
    env["OPENCODE_PERMISSION"] = "{}"

    probes = sandbox_probe(a.gateway_socket, env)

    ws = Path(tempfile.mkdtemp(prefix="h2q-oc-"))
    (ws / "calc.py").write_text(CALC)
    (ws / "test_calc.py").write_text(TEST)
    (ws / "opencode.json").write_text(json.dumps({"agent": {"build": {"steps": a.steps}}}))
    env["OPENCODE_PERMISSION"] = json.dumps({"external_directory": {"*": "deny", str(ws): "allow",
                                                                   f"{ws}/**": "allow"}})
    prompt = ("There is a bug in calc.py. Fix it so that `python3 test_calc.py` prints ALL TESTS PASS. "
              "Run the test to verify, then reply with one sentence describing the fix.")
    cmd = [str(SANDBOX), "--workspace", str(ws), "--", str(config.BUN), "run", "--cwd",
           str(config.OPENCODE_DIR / "packages" / "opencode"), "--conditions=browser", "src/index.ts",
           "run", prompt, "--dir", str(ws), "--model", spec.runtime_id("opencode"), "--format", "json"]
    before = len(gateway_events(a.gateway_events))
    t0 = time.monotonic()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=900, cwd=ws)
    wall = time.monotonic() - t0
    events = gateway_events(a.gateway_events)[before:]
    tools, texts, errors = [], [], []
    for line in p.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        part = ev.get("part") if isinstance(ev.get("part"), dict) else ev
        if part.get("type") == "tool":
            st = part.get("state") or {}
            tools.append({"tool": part.get("tool"), "status": st.get("status"),
                          "input": json.dumps(st.get("input"))[:200]})
        elif part.get("type") == "text":
            texts.append(part.get("text", ""))
        if ev.get("error"):
            errors.append(str(ev["error"])[:300])
    test = subprocess.run([str(REPO_ROOT / ".venv/bin/python"), "test_calc.py"], cwd=ws,
                          capture_output=True, text=True)
    fixed = (ws / "calc.py").read_text()
    report = {
        "profile": a.profile,
        "runtime_model": spec.runtime_id("opencode"),
        "model_fingerprint": models.fingerprint,
        "opencode_rc": p.returncode,
        "wall_s": round(wall, 1),
        "tool_calls": tools,
        "edit_tool_used": any(t["tool"] in ("edit", "write", "patch", "multiedit") for t in tools),
        "bash_tool_used": any(t["tool"] == "bash" for t in tools),
        "file_modified": fixed != CALC,
        "test_passes_after": "ALL TESTS PASS" in test.stdout,
        "final_text": (texts[-1] if texts else "")[:400],
        "errors": errors,
        "stderr_tail": p.stderr[-400:] if p.returncode else "",
        "gateway_requests": len(events),
        "gateway_models": sorted({e.get("model") for e in events if e.get("model")}),
        "gateway_rejections": [e for e in events if e.get("rejected")],
        "gateway_prompt_tokens": sum(int(e.get("prompt_tokens") or 0) for e in events),
        "gateway_completion_tokens": sum(int(e.get("completion_tokens") or 0) for e in events),
        "sandbox_network_probes": probes,
    }
    blocked = all(str(probes.get(k, "")).startswith("blocked") for k in (
        "openrouter_https", "openai_https", "vertex_dns", "host_vllm_8000", "public_ip_1_1_1_1"))
    report["network_fence_ok"] = blocked and probes.get("gateway_relay") == "REACHABLE" and not probes.get("secret_env")
    report["pass"] = bool(report["network_fence_ok"] and report["file_modified"] and report["test_passes_after"]
                          and report["gateway_requests"] > 0 and report["gateway_models"] == [spec.model_id]
                          and report["edit_tool_used"])
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("pass", "network_fence_ok", "file_modified", "test_passes_after",
                                              "edit_tool_used", "bash_tool_used", "gateway_requests",
                                              "gateway_models", "wall_s", "opencode_rc")}, indent=2))
    print("probes:", json.dumps(probes))
    print("tools:", [t["tool"] + ":" + str(t["status"]) for t in tools])
    print("final:", report["final_text"][:200], report["errors"][:2], report["stderr_tail"][-300:])
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
