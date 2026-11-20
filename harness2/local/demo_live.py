"""One complete Harness² task with every LLM role on the self-hosted Qwen.

Same workflow as ``harness2-demo`` (``schedule.run_domain``: base rollouts -> INV/DOM proposals
-> probes -> composition -> selection -> experience reflection -> library), but the scripted
DemoProposer is replaced by the real ``Proposer`` on the ``local-qwen`` channel.  Every model
session runs in the network-less sandbox and reaches only the local gateway.  The executor stays
the deterministic ledger script, so the outcome is exactly checkable: the hidden check is whether
the final harness reports the signed total of each ledger (never shown to the model).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

from .. import config
from ..core.proposer import Proposer
from ..core.schedule import mode_token, run_domain
from ..core.spec import ChannelSpec
from ..demo import DemoAdapter
from ..model_config import provider_environment, resolve_run_model_config
from . import provenance
from .guard import assert_env_clean

SANDBOX = Path(__file__).resolve().parent / "sandbox.py"


def install_sandboxed_bun(wrapper: Path, real_bun: Path) -> Path:
    """config.BUN replacement: every OpenCode session goes through the local-only sandbox."""
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    wrapper.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "args = sys.argv[1:]\n"
        "ws = args[args.index('--dir') + 1] if '--dir' in args else os.getcwd()\n"
        f"cmd = [{sys.executable!r}, {str(SANDBOX)!r}, '--workspace', ws, '--', {str(real_bun)!r}, *args]\n"
        "os.execv(cmd[0], cmd)\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o700)
    return wrapper


def hidden_check(adapter: DemoAdapter, harness_dir: Path, task_id: str) -> dict:
    ledger = adapter.task_files(task_id) / "ledger.csv"
    lines = ledger.read_text().splitlines()[1:]
    expected = sum((Decimal(x) for x in lines if x.strip()), Decimal(0))
    script = harness_dir / "scripts" / "summarize.py"
    try:
        out = subprocess.run([sys.executable, str(script), str(ledger)], capture_output=True,
                             text=True, timeout=20).stdout.strip()
    except Exception as exc:  # broken harness == utility 0
        out = f"error: {exc}"
    return {"task": task_id, "expected": f"Total: {expected:.2f}", "actual": out,
            "utility": 1.0 if out == f"Total: {expected:.2f}" else 0.0}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", default="local_qwen")
    ap.add_argument("--output", type=Path)
    ap.add_argument("--k", type=int, default=1)
    ap.add_argument("--mode", choices=("parallel", "sequential"), default="parallel")
    ap.add_argument("--tasks", default="ledger-1", help="comma list of ledger-1,ledger-2")
    ap.add_argument("--steps", type=int, default=30, help="OpenCode steps per model session")
    ap.add_argument("--gateway-socket", default=os.environ.get("HARNESS2_LOCAL_GATEWAY_SOCKET"))
    ap.add_argument("--gateway-events", type=Path)
    a = ap.parse_args(argv)
    if not a.gateway_socket or not Path(a.gateway_socket).exists():
        ap.error("start the local gateway first (scripts/local_qwen/start_server.sh)")
    os.environ["HARNESS2_LOCAL_GATEWAY_SOCKET"] = a.gateway_socket
    models = resolve_run_model_config(profile=a.profile, local_only=True)
    assert_env_clean(provider_environment(models.improver, os.environ))
    root = (a.output or config.ROOT / "runs" / "local_demo" / models.boundary
            / time.strftime("%Y%m%dT%H%M%S")).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=False)
    real_bun = config.BUN
    config.BUN = install_sandboxed_bun(root / "bin" / "sandboxed-bun", real_bun)
    adapter = DemoAdapter(root)

    def channel(spec):
        return ChannelSpec("opencode", spec.runtime_id("opencode"), effort="", steps=a.steps,
                           timeout=900, model_spec=spec)

    adapter.spec = adapter.spec.__class__(**{**adapter.spec.__dict__, "channels": {
        "proposer": channel(models.improver), "selector": channel(models.selector)}})
    prop = Proposer(adapter.spec.channels["proposer"], audit_dir=root / "_audit", attempts=1)
    sel = Proposer(adapter.spec.channels["selector"], audit_dir=root / "_audit_selector", attempts=1)
    tasks = [t for t in a.tasks.split(",") if t]
    before = 0
    if a.gateway_events and a.gateway_events.is_file():
        before = len(a.gateway_events.read_text().splitlines())
    t0 = time.monotonic()
    result = run_domain("accounting", tasks, a.k, adapter=adapter, prop=prop, runs_root=adapter.spec.runs_root,
                        library_root=root / "library" / f"k{a.k}", modes=(mode_token(a.mode),),
                        selector_prop=sel)
    wall = time.monotonic() - t0
    hidden = []
    for task in result.get("tasks", []):
        tid = task.get("task_id") or task.get("task")
        for sel_path in sorted(Path(adapter.spec.runs_root).glob(f"*/{tid}/selection/*/selection.json")):
            sel_doc = json.loads(sel_path.read_text())
            task_dir = sel_path.parents[2]
            chosen = sel_doc.get("chosen_label") or "base"
            row = {"status": task.get("status"), "chosen": chosen, "why": sel_doc.get("why", "")[:200]}
            row.update(hidden_check(adapter, task_dir / "harnesses" / ("base" if sel_doc.get("chosen_is_base") else chosen), tid))
            row["all_candidates"] = {h.name: hidden_check(adapter, h, tid)["utility"]
                                     for h in sorted((task_dir / "harnesses").iterdir()) if h.is_dir()}
            hidden.append(row)
    events = []
    if a.gateway_events and a.gateway_events.is_file():
        events = [json.loads(x) for x in a.gateway_events.read_text().splitlines()[before:] if x.strip()]
    report = {
        "profile": a.profile, "model": models.improver.ref, "fingerprint": models.fingerprint,
        "k": a.k, "mode": a.mode, "tasks": tasks, "steps": a.steps, "wall_s": round(wall, 1),
        "done": result.get("done"), "failed": result.get("failed"),
        "execution_count": adapter.execution_count,
        "proposer_calls": len(prop._calls), "selector_calls": len(sel._calls),
        "proposer_ok": sum(1 for r in prop._calls if r.ok), "selector_ok": sum(1 for r in sel._calls if r.ok),
        "proposer_labels": [r.label.split(".")[0] for r in prop._calls],
        "hidden": hidden,
        "gateway_requests": len([e for e in events if e.get("model")]),
        "gateway_models": sorted({e["model"] for e in events if e.get("model")}),
        "gateway_rejections": len([e for e in events if e.get("rejected")]),
        "hosted_provider_requests": 0,
        "git": provenance.git_revision(config.ROOT), "serving": provenance.serving_record(),
        "raw_result": result,
    }
    (root / "local_demo_report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps({k: report[k] for k in ("done", "failed", "wall_s", "execution_count", "proposer_calls",
                                             "proposer_ok", "selector_calls", "selector_ok", "proposer_labels",
                                             "gateway_requests", "gateway_models")}, indent=2, default=str))
    print("hidden:", json.dumps([{k: h.get(k) for k in ("task", "expected", "actual", "utility", "note")} for h in hidden]))
    print("report:", root / "local_demo_report.json")
    return 0 if result.get("failed", 1) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
