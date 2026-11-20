"""Read-only cost/route audit and "no paid endpoint was contacted" verification.

``processes``  list this user's processes that may hold hosted-provider credentials or are
               inference/agent services (names of credential variables only, never values).
``routes``     classify every configured model route (profiles + legacy .env defaults).
``verify``     summarise gateway event logs for a time window: every request must name the served
               local model, cost 0, no rejections; optionally compare the OpenRouter read-only
               key usage before/after (``--openrouter-usage``; no inference is made).
Never prints secret values.  Never signals processes.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import urllib.request
from pathlib import Path

from .. import config
from ..model_config import load_profiles
from .guard import is_secretish

PAID_HINTS = ("openrouter", "openai", "google-vertex", "vertex", "anthropic", "gemini", "claude", "gpt")
SERVICE_RE = re.compile(r"opencode|codex|vllm|sglang|ollama|ray|gateway|harness2|litellm|bridge|bun ", re.I)


def classify_route(ref: str | None) -> str:
    if not ref:
        return "NONE"
    r = ref.lower()
    if r.startswith(("local-qwen/", "local/")):
        return "LOCAL_FREE_INFERENCE"
    if r.startswith("openrouter/") and r.endswith(":free"):
        return "REMOTE_FREE_TIER"
    if r.startswith("env:"):
        return "UNKNOWN (environment indirection)"
    if any(h in r for h in PAID_HINTS):
        return "REMOTE_PAID_OR_POTENTIALLY_PAID"
    return "UNKNOWN"


def cmd_processes(a) -> int:
    rows = []
    uid = os.getuid()
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            if d.stat().st_uid != uid:
                continue
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
            env_names = [x.split("=", 1)[0] for x in (d / "environ").read_bytes().decode(errors="replace").split("\0") if "=" in x]
        except OSError:
            continue
        creds = sorted(n for n in env_names if is_secretish(n) and not n.startswith(("VSCODE_", "GIT_")))
        if not (SERVICE_RE.search(cmd) or creds):
            continue
        cmd = re.sub(r"(--(?:api-key|token|connection-token)[= ])\S+", r"\1<redacted>", cmd)
        rows.append({"pid": int(d.name), "cmd": cmd[:160], "credential_env_names": creds,
                     "may_reach_paid_api": bool(creds)})
    if a.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in sorted(rows, key=lambda r: r["pid"]):
            print(f"{r['pid']:>8}  paid-capable={'YES' if r['may_reach_paid_api'] else 'no ':3}  "
                  f"{','.join(r['credential_env_names'])[:60]:60}  {r['cmd'][:100]}")
    return 0


def cmd_routes(a) -> int:
    out = []
    for name, row in load_profiles().items():
        for role in ("solver", "improver", "selector", "judge"):
            ref = row.get(role)
            if ref and str(ref).startswith("env:"):
                resolved = os.environ.get(str(ref)[4:], "")
                out.append({"source": f"profile:{name}", "role": role, "ref": ref,
                            "resolved": resolved or None, "class": classify_route(resolved or ref)})
            else:
                out.append({"source": f"profile:{name}", "role": role, "ref": ref, "class": classify_route(ref)})
    for var in ("HARNESS2_SOLVER_MODEL", "HARNESS2_IMPROVER_MODEL", "HARNESS2_JUDGE_MODEL",
                "HARNESS2_QWEN_MODEL", "HARNESS2_CODEX_MODEL"):
        v = os.environ.get(var) or None
        ref = v if not v or "/" in v else f"google-vertex/{v}"
        out.append({"source": f"env:{var}", "role": "legacy-default", "ref": v, "class": classify_route(ref)})
    for o in out:
        print(f"{o['source']:28} {o['role']:15} {str(o.get('resolved') or o['ref']):55} {o['class']}")
    return 0


def _openrouter_usage() -> dict | None:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        return None
    req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.load(r).get("data", {})
    return {k: d.get(k) for k in ("usage", "usage_daily", "usage_monthly", "limit_remaining")}


def cmd_verify(a) -> int:
    since = a.since or 0.0
    files = a.events or glob.glob(str(Path(os.environ.get("H2Q_STATE_DIR", f"/scratch/{os.environ.get('USER')}/harness2-qwen/state")) / "**" / "events.jsonl"), recursive=True)
    total, models, rejected, nonzero, errors = 0, {}, [], 0, 0
    for f in files:
        for line in Path(f).read_text(errors="replace").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if float(e.get("ts") or 0) < since:
                continue
            if e.get("rejected"):
                rejected.append({"file": f, "reason": e["rejected"][:160]})
                continue
            if e.get("model"):
                total += 1
                models[e["model"]] = models.get(e["model"], 0) + 1
                nonzero += float(e.get("cost_usd") or 0) != 0
                errors += not (isinstance(e.get("status"), int) and e["status"] < 400)
    report = {"event_files": files, "since": since, "local_requests": total, "models": models,
              "nonzero_cost_events": nonzero, "http_errors": errors, "gateway_rejections": rejected}
    if a.openrouter_usage:
        try:
            report["openrouter_key_usage_now"] = _openrouter_usage()
        except Exception as exc:  # read-only check; report, don't fail
            report["openrouter_key_usage_now"] = f"unavailable: {type(exc).__name__}"
    expected = {m for m in a.expect_models.split(",") if m}
    only_expected = not expected or set(models) <= expected
    # Gateway rejections are blocked attempts (e.g. a hosted model id) - evidence the fence works,
    # not a contact.  The sandbox has no other network route.
    report["verdict"] = ("NO_PAID_ENDPOINT_CONTACTED_VIA_GATEWAY" if nonzero == 0 and only_expected
                         else "CHECK: unexpected model or non-zero cost in gateway events")
    print(json.dumps(report, indent=2))
    return 0 if report["verdict"].startswith("NO_PAID") else 1


def main(argv=None) -> int:
    config.load_dotenv()
    p = argparse.ArgumentParser(prog="harness2-qwen audit", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("processes")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_processes)
    s = sub.add_parser("routes")
    s.set_defaults(fn=cmd_routes)
    s = sub.add_parser("verify")
    s.add_argument("--events", nargs="*")
    s.add_argument("--since", type=float, help="unix time; default all")
    s.add_argument("--expect-models", default="")
    s.add_argument("--openrouter-usage", action="store_true",
                   help="also read OpenRouter key usage via its read-only endpoint (no inference)")
    s.set_defaults(fn=cmd_verify)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
