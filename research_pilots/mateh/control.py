"""Read progress and request graceful shutdown of exactly one owned collection process."""

from __future__ import annotations

import argparse
import json
import os
import signal
import time
from collections import Counter
from pathlib import Path

from harness2.local.locks import boot_id, pid_start_ticks

from .io import load


def owned(record):
    pid = record["pid"]
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
        return (
            record["uid"] == os.getuid() == Path(f"/proc/{pid}").stat().st_uid
            and record["boot_id"] == boot_id()
            and record["pid_start"] == pid_start_ticks(pid)
            and b"research_pilots.mateh.collect" in cmd
            and b"--worker" not in cmd
        )
    except (OSError, KeyError):
        return False


def progress(root):
    queue = load(root / "queue.json")
    counts = Counter(r["status"] for r in queue["tasks"].values())
    attempted = [r for r in queue["tasks"].values() if r.get("attempts")]
    elapsed = time.time() - queue["created"]
    completed = counts["done"] + counts["failed"]
    rate = completed / elapsed if elapsed > 0 else 0
    return {
        "counts": dict(counts),
        "attempted": len(attempted),
        "elapsed_s": elapsed,
        "completed_per_hour": rate * 3600,
        "estimated_remaining_s": (counts["pending"] + counts["running"]) / rate if rate else None,
        "failures": dict(
            Counter(
                r.get("category", "UNKNOWN")
                for r in queue["tasks"].values()
                if r["status"] == "failed"
            )
        ),
        "process_alive_and_owned": owned(load(root / "process.json"))
        if (root / "process.json").exists()
        else False,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("monitor", "stop"))
    p.add_argument("--experiment", required=True, type=Path)
    a = p.parse_args(argv)
    if a.action == "monitor":
        print(json.dumps(progress(a.experiment), indent=2))
    else:
        record = load(a.experiment / "process.json")
        if not owned(record):
            raise RuntimeError("refusing signal: ownership/process identity not confirmed")
        os.kill(record["pid"], signal.SIGTERM)
        print(
            "Graceful stop requested; no new tasks will start. Active tasks drain and checkpoint."
        )
        print(
            "Persistent servers are untouched. Stop a dedicated deployment with the Phase 7 stop_server.sh."
        )


if __name__ == "__main__":
    main()
