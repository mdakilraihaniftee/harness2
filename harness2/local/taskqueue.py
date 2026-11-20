"""Durable bounded-concurrency task queue with checkpoint/resume (Phase J).

* State is one JSON file per queue, rewritten atomically after every transition.
* ``done`` tasks are never re-run on resume; ``running`` tasks found at startup were interrupted
  (crash/SIGKILL/preemption) and go back to ``pending`` with their attempt count kept.
* SIGTERM/SIGINT: stop assigning new work, let running tasks finish within ``grace_seconds``,
  checkpoint, exit with code 143/130.  Slurm sends SIGTERM before the time limit (see
  ``--signal`` in the sbatch scripts).
* Before assigning each task the ``healthy`` callback must return True; if it does not, the
  queue stops assigning (no fallback endpoint exists) and waits up to ``unhealthy_timeout``.
* Retries are bounded; failure categories come from the exception (``categorize``).
"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

RETRYABLE = {"TRANSPORT", "SERVER_UNAVAILABLE", "TIMEOUT"}


class TaskFailure(Exception):
    def __init__(self, category: str, message: str = ""):
        super().__init__(message or category)
        self.category = category


def categorize(exc: BaseException) -> str:
    if isinstance(exc, TaskFailure):
        return exc.category
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, (ConnectionError, OSError)):
        return "TRANSPORT"
    return "TASK_ERROR"


@dataclass
class QueueResult:
    done: int
    failed: int
    pending: int
    interrupted: bool


class TaskQueue:
    def __init__(self, state_path: Path, task_ids: list[str], *, max_retries: int = 1):
        self.path = Path(state_path)
        self.lock = threading.Lock()
        self.max_retries = max_retries
        if self.path.is_file():
            self.state = json.loads(self.path.read_text())
            known = set(self.state["tasks"])
            for tid in task_ids:
                if tid not in known:
                    self.state["tasks"][tid] = {"status": "pending", "attempts": 0}
            for tid, rec in self.state["tasks"].items():
                if rec["status"] == "running":
                    rec["status"] = "pending"
                    rec.setdefault("history", []).append({"event": "interrupted_recovered", "ts": time.time()})
            self.state["resumes"] = self.state.get("resumes", 0) + 1
        else:
            self.state = {"created": time.time(), "resumes": 0,
                          "tasks": {t: {"status": "pending", "attempts": 0} for t in task_ids}}
        self.order = list(task_ids) + [t for t in self.state["tasks"] if t not in task_ids]
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2, default=str))
        os.replace(tmp, self.path)

    def _set(self, tid: str, **kw) -> None:
        with self.lock:
            rec = self.state["tasks"][tid]
            rec.update(kw)
            rec.setdefault("history", []).append({"ts": time.time(), **{k: v for k, v in kw.items()
                                                                         if k in ("status", "category")}})
            self._save()

    def pending(self) -> list[str]:
        return [t for t in self.order if self.state["tasks"][t]["status"] == "pending"]

    def run(self, fn: Callable[[str], dict], *, max_concurrent: int = 1,
            healthy: Callable[[], bool] = lambda: True, unhealthy_timeout: float = 300,
            grace_seconds: float = 600, install_signals: bool = True) -> QueueResult:
        stop = threading.Event()
        signalled = {"sig": None}

        def handler(signum, _frame):
            signalled["sig"] = signum
            stop.set()

        old = {}
        if install_signals and threading.current_thread() is threading.main_thread():
            for s in (signal.SIGTERM, signal.SIGINT):
                old[s] = signal.signal(s, handler)
        try:
            with ThreadPoolExecutor(max_workers=max_concurrent) as pool:
                running = {}
                queue = self.pending()
                while (queue or running) and not stop.is_set():
                    while queue and len(running) < max_concurrent and not stop.is_set():
                        t0 = time.monotonic()
                        while not healthy():
                            if stop.is_set() or time.monotonic() - t0 > unhealthy_timeout:
                                stop.set()
                                self.state["stopped_reason"] = "SERVER_UNAVAILABLE: no healthy local endpoint"
                                self._save()
                                break
                            time.sleep(5)
                        if stop.is_set():
                            break
                        tid = queue.pop(0)
                        attempts = self.state["tasks"][tid]["attempts"] + 1
                        self._set(tid, status="running", attempts=attempts, started=time.time())
                        running[pool.submit(fn, tid)] = tid
                    if not running:
                        break
                    finished, _ = wait(list(running), timeout=1.0, return_when=FIRST_COMPLETED)
                    for fut in finished:
                        tid = running.pop(fut)
                        try:
                            out = fut.result()
                            self._set(tid, status="done", finished=time.time(), result=out)
                        except BaseException as exc:  # noqa: BLE001 - categorise every failure
                            cat = categorize(exc)
                            rec = self.state["tasks"][tid]
                            if cat in RETRYABLE and rec["attempts"] <= self.max_retries:
                                self._set(tid, status="pending", category=cat, error=str(exc)[:500])
                                queue.append(tid)
                            else:
                                self._set(tid, status="failed", category=cat, error=str(exc)[:500])
                if running:  # graceful drain after a signal
                    deadline = time.monotonic() + grace_seconds
                    for fut, tid in list(running.items()):
                        try:
                            out = fut.result(timeout=max(0.0, deadline - time.monotonic()))
                            self._set(tid, status="done", finished=time.time(), result=out)
                        except BaseException as exc:  # noqa: BLE001
                            self._set(tid, status="pending", category="INTERRUPTED", error=str(exc)[:300])
        finally:
            for s, h in old.items():
                signal.signal(s, h)
        counts = {s: sum(1 for r in self.state["tasks"].values() if r["status"] == s)
                  for s in ("done", "failed", "pending")}
        return QueueResult(counts["done"], counts["failed"], counts["pending"], stop.is_set())


__all__ = ["QueueResult", "TaskFailure", "TaskQueue", "categorize"]
