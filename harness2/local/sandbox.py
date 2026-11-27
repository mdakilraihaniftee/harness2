#!/usr/bin/env python3
"""Network-less agent sandbox whose ONLY model route is the local gateway Unix socket.

Usage (as a Harness² launcher, see research_pilots.record_agent_trace / install_trace_launcher):

    python -m harness2.local.sandbox --workspace DIR -- <bun> run ... opencode ... run ...

* ``bwrap --unshare-all``: new, empty network namespace; no route to the internet, to other
  hosts, or even to the host's own loopback services.  The process cannot reach OpenRouter,
  OpenAI, Vertex, Anthropic or models.dev regardless of configuration.
* The host-side gateway socket (``HARNESS2_LOCAL_GATEWAY_SOCKET``) is bind-mounted at
  ``/run/harness2-local/gateway.sock``; an in-sandbox relay exposes it on 127.0.0.1:18080.
* ``--clearenv``: no credential of any kind is visible inside; the OpenCode config is rewritten
  so the only enabled provider is ``local-qwen`` at the relay URL.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

RELAY_PORT = 18080
IN_SANDBOX_SOCKET = "/run/harness2-local/gateway.sock"


def sandbox_opencode_config(raw: str | None) -> str:
    cfg = json.loads(raw) if raw else {}
    prov = (cfg.get("provider") or {}).get("local-qwen")
    if not prov:
        raise ValueError("OPENCODE_CONFIG_CONTENT lacks the local-qwen provider; refusing to launch")
    if set(cfg.get("enabled_providers") or []) != {"local-qwen"}:
        raise ValueError("enabled_providers must be exactly ['local-qwen'] in local-only mode")
    prov.setdefault("options", {})["baseURL"] = f"http://127.0.0.1:{RELAY_PORT}/v1"
    prov["options"]["apiKey"] = "harness2-local-sandbox"  # gateway socket needs no key
    return json.dumps(cfg)


def _venv_base(root: Path) -> tuple[Path, Path]:
    """(as-referenced, resolved) interpreter installation behind the Harness² venv.  uv links
    the venv through a version-alias symlink, so both paths must exist inside the sandbox."""
    cfg = root / ".venv" / "pyvenv.cfg"
    for line in cfg.read_text().splitlines() if cfg.is_file() else []:
        if line.split("=", 1)[0].strip() == "home":
            home = Path(line.split("=", 1)[1].strip()).parent
            return home, home.resolve()
    base = Path(sys.base_prefix)
    return base, base.resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("a command is required after --")
    workspace = args.workspace.resolve(strict=True)
    root = Path(__file__).resolve().parents[2]
    if not (workspace.is_relative_to(root / "runs") or workspace.is_relative_to("/tmp")
            or workspace.is_relative_to(root / "research_pilots")):
        parser.error("workspace must be staged under runs/, research_pilots/ or /tmp/")
    sock = os.environ.get("HARNESS2_LOCAL_GATEWAY_SOCKET")
    if not sock or not Path(sock).exists():
        parser.exit(1, "BLOCKED: HARNESS2_LOCAL_GATEWAY_SOCKET is missing; start the local gateway.\n")
    try:
        oc_config = sandbox_opencode_config(os.environ.get("OPENCODE_CONFIG_CONTENT"))
    except ValueError as exc:
        parser.exit(1, f"BLOCKED: {exc}\n")
    if os.environ.get("MATEH_BOUNDARY_DIR"):
        parsed_config = json.loads(oc_config)
        parsed_config.setdefault("tools", {})["task"] = False
        oc_config = json.dumps(parsed_config)
    bwrap = shutil.which("bwrap")
    if not bwrap:
        parser.exit(1, "BLOCKED: bubblewrap (bwrap) is required for local-only agent sandboxing.\n")

    cmd = [bwrap, "--die-with-parent", "--new-session", "--unshare-all", "--cap-drop", "ALL"]
    # /etc/hosts + nsswitch let "localhost" resolve without DNS (there is no DNS server in the
    # empty network namespace, so any lookup that falls through to DNS fails immediately).
    readonly = [Path(p) for p in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ssl/certs",
                                  "/etc/alternatives", "/etc/hosts", "/etc/nsswitch.conf",
                                  "/etc/passwd", "/etc/group")]
    alias, real = _venv_base(root)
    if alias != real:
        cmd += ["--ro-bind", str(real), str(alias)]
    readonly += [Path(sys.base_prefix).resolve(), real, root / ".venv", root / "dependencies/opencode",
                 root / "dependencies/tools", root / "harness2" / "local"]
    for p in dict.fromkeys(readonly):
        if p.exists():
            cmd += ["--ro-bind", str(p), str(p)]
    relay = root / "harness2" / "local" / "uds_relay.py"
    cmd += [
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/home/sandbox",
        "--dir", "/run/harness2-local", "--bind", str(Path(sock).resolve()), IN_SANDBOX_SOCKET,
        "--bind", str(workspace), str(workspace), "--chdir", str(workspace), "--clearenv",
    ]
    env = {
        "HOME": "/home/sandbox",
        # dependencies/tools/bin holds the pinned ripgrep: OpenCode otherwise downloads it from
        # GitHub at startup, which blocks forever in a network-less sandbox.
        "PATH": f"{root}/dependencies/tools/bin:{root}/.venv/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "XDG_DATA_HOME": str(workspace / ".ocdata"),
        "XDG_STATE_HOME": str(workspace / ".ocstate"),
        "XDG_CACHE_HOME": str(workspace / ".occache"),
        "OPENCODE_CONFIG_CONTENT": oc_config,
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_SHARE": "1",
        "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
        "HARNESS2_LOCAL_ONLY": "1",
    }
    for key in ("OPENCODE_PERMISSION", "OPENCODE_EXPERIMENTAL_OUTPUT_TOKEN_MAX"):
        if key in os.environ:
            env[key] = os.environ[key]
    for k, v in env.items():
        cmd += ["--setenv", k, v]
    # MATE-H opt-in: raw boundary records live outside the editable agent workspace.
    boundary = os.environ.get("MATEH_BOUNDARY_DIR")
    if boundary:
        boundary_path = Path(boundary).resolve(strict=True)
        if not boundary_path.is_relative_to(root / "research_pilots" / "mateh" / "results"):
            parser.error("MATEH_BOUNDARY_DIR must be in private MATE-H results")
        cmd += ["--bind", str(boundary_path), "/run/mateh-boundary",
                "--setenv", "MATEH_BOUNDARY_DIR", "/run/mateh-boundary"]
        if (workspace / "output").is_dir():
            cmd += ["--ro-bind", str(workspace / "output"), "/run/mateh-artifacts",
                    "--setenv", "MATEH_ARTIFACT_DIR", "/run/mateh-artifacts"]
    # Document tools are opt-in and mounted without benchmark tasks or grading criteria.
    if os.environ.get("MATEH_DOCUMENT_TOOLS") == "1":
        lab_venv = root / "dependencies" / "harvey-labs" / ".venv"
        lab_cfg = lab_venv / "pyvenv.cfg"
        if lab_cfg.is_file():
            cmd += ["--ro-bind", str(lab_venv), str(lab_venv)]
            for line in lab_cfg.read_text().splitlines():
                if line.split("=", 1)[0].strip() == "home":
                    base = Path(line.split("=", 1)[1].strip()).parent
                    for p in dict.fromkeys((base, base.resolve())):
                        if p.exists():
                            cmd += ["--ro-bind", str(p), str(p)]
            cmd += ["--setenv", "PATH", f"{lab_venv}/bin:{env['PATH']}"]
    py = str(root / ".venv" / "bin" / "python")
    script = (
        f'{py} -I {relay} {RELAY_PORT} {IN_SANDBOX_SOCKET} /tmp/relay.ready & '
        'i=0; while [ ! -f /tmp/relay.ready ] && [ $i -lt 200 ]; do sleep 0.05; i=$((i+1)); done; '
        '[ -f /tmp/relay.ready ] || { echo "relay failed" >&2; exit 97; }; exec "$@"'
    )
    cmd += ["--", "/bin/sh", "-c", script, "harness2-sandbox", *command]
    # stdin MUST be closed: `opencode run` appends all of stdin to the prompt when stdin is not a
    # TTY, so an inherited pipe/socket either hangs the session forever or contaminates the task.
    return subprocess.call(cmd, stdin=subprocess.DEVNULL)


if __name__ == "__main__":
    raise SystemExit(main())
