"""Resumable multi-sample Phase 7 runs (checkpointed TaskQueue; safe under SIGTERM/preemption).

Each sample is one invocation of ``research_pilots.phase7.live`` with a deterministic sample ID
(``<prefix>-NNN``).  Completed samples are never re-run; an interrupted sample is re-run under
the SAME ID only if it produced no result directory (live.py refuses to overwrite one).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from harness2.local.smoke import Client
from harness2.local.taskqueue import TaskFailure, TaskQueue

from . import REPO_ROOT, RESULTS


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--prefix", required=True)
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--state", type=Path, help="queue checkpoint (default results/queues/<prefix>.json)")
    ap.add_argument("--gateway-socket", default=os.environ.get("HARNESS2_LOCAL_GATEWAY_SOCKET"))
    ap.add_argument("--max-concurrent", type=int, default=1,
                    help="parallel composer sessions (each is isolated; bounded by gateway backpressure)")
    ap.add_argument("live_args", nargs=argparse.REMAINDER, help="-- then arguments for phase7.live")
    a = ap.parse_args(argv)
    extra = a.live_args[1:] if a.live_args[:1] == ["--"] else a.live_args
    if not a.gateway_socket:
        ap.error("--gateway-socket required")
    events = str(Path(a.gateway_socket).with_name("events.jsonl"))
    ids = [f"{a.prefix}-{i:03d}" for i in range(1, a.samples + 1)]
    q = TaskQueue(a.state or RESULTS / "queues" / f"{a.prefix}.json", ids, max_retries=1)

    def healthy() -> bool:
        try:
            code, _, _ = Client("http://localhost/v1", None, a.gateway_socket).call("GET", "/models", timeout=10)
            return code == 200
        except Exception:
            return False

    def run(sample: str) -> dict:
        cmd = [sys.executable, "-m", "research_pilots.phase7.live", "--sample-id", sample,
               "--gateway-socket", a.gateway_socket, "--gateway-events", events, *extra]
        p = subprocess.run(cmd, cwd=REPO_ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        lines = [x for x in p.stdout.splitlines() if x.startswith("[")]
        print(f"{sample}: rc={p.returncode} " + " | ".join(lines), flush=True)
        if p.returncode not in (0, 2):  # 2 == completed with an invalid/negative model decision
            raise TaskFailure("TRANSPORT" if "unreachable" in p.stderr else "TASK_ERROR", p.stderr[-400:])
        return {"rc": p.returncode, "lines": lines}

    res = q.run(run, max_concurrent=a.max_concurrent, healthy=healthy)
    print(json.dumps(res.__dict__))
    return 0 if not res.interrupted and res.failed == 0 else 3


if __name__ == "__main__":
    raise SystemExit(main())
