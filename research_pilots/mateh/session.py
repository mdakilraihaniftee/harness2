"""Launch one real agent session, preserve private raw streams, bound model concurrency."""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

from harness2 import config

from .io import save


def parent_death_guard():
    """Linux child exits if its supervisor dies, including an external SIGKILL timeout."""
    parent = os.getppid()
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_PDEATHSIG failed")
    if os.getppid() != parent:
        os._exit(137)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--bun", required=True)
    p.add_argument("--slots", type=Path, required=True)
    p.add_argument("--max-requests", type=int, required=True)
    p.add_argument("--timeout", type=int, default=1800)
    a, command = p.parse_known_args(argv)
    if command[:1] == ["--"]:
        command = command[1:]
    ws = Path(command[command.index("--dir") + 1]).resolve() if "--dir" in command else Path.cwd()
    trace = a.root / uuid4().hex
    trace.mkdir(parents=True, mode=0o700)
    raw = trace / "boundary"
    raw.mkdir(mode=0o700)
    a.slots.mkdir(parents=True, exist_ok=True, mode=0o700)
    env = dict(os.environ, MATEH_BOUNDARY_DIR=str(raw))
    # One in-flight model request per OpenCode session (task delegation is disabled by benchmark).
    # The gateway enforces its own global request cap as well.
    handles = []
    held = None
    t0 = time.monotonic()
    try:
        for i in range(a.max_requests):
            handles.append((a.slots / f"slot-{i}").open("a"))
        while held is None:
            for f in handles:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    held = f
                    break
                except BlockingIOError:
                    continue
            if held is None:
                time.sleep(0.1)
        cmd = [
            sys.executable,
            str(config.ROOT / "harness2/local/sandbox.py"),
            "--workspace",
            str(ws),
            "--",
            a.bun,
            *command,
        ]
        with (trace / "events.jsonl").open("wb") as out, (trace / "stderr.log").open("wb") as err:
            child = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=err,
                env=env,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=parent_death_guard,
            )

            def stop(sig, _frame):
                try:
                    os.killpg(child.pid, sig)
                except ProcessLookupError:
                    pass

            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            timed_out = threading.Event()

            def expire():
                timed_out.set()
                stop(signal.SIGTERM, None)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    stop(signal.SIGKILL, None)

            timer = threading.Timer(a.timeout, expire)
            timer.daemon = True
            timer.start()
            assert child.stdout is not None
            for line in child.stdout:
                out.write(line)
                out.flush()
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
            rc = child.wait()
            timer.cancel()
        save(
            trace / "session.json",
            {
                "workspace": str(ws),
                "label": os.environ.get("MATEH_SESSION_LABEL"),
                "exit_code": rc,
                "timed_out": timed_out.is_set(),
                "wall_s": time.monotonic() - t0,
            },
        )
        return rc
    finally:
        for f in handles:
            f.close()


def install_wrapper(
    path: Path, trace_root: Path, slots: Path, max_requests: int, timeout: int = 1800
):
    path.parent.mkdir(parents=True, exist_ok=True)
    module = Path(__file__).resolve()
    code = (
        f"#!{sys.executable}\nimport os, sys\n"
        f"cmd = [{sys.executable!r}, {str(module)!r}, '--root', {str(trace_root)!r}, "
        f"'--bun', {str(config.BUN)!r}, '--slots', {str(slots)!r}, "
        f"'--max-requests', {str(max_requests)!r}, '--timeout', {str(timeout)!r}, '--', *sys.argv[1:]]\n"
        "os.execv(cmd[0], cmd)\n"
    )
    # Direct execution needs repository imports even when Proposer changes cwd.
    code = code.replace(
        "import os, sys\n", f"import os, sys\nsys.path.insert(0, {str(config.ROOT)!r})\n"
    )
    # -m keeps package-relative imports working; cwd may be a temporary evidence workspace.
    code = code.replace(
        f"{str(module)!r}, '--root'", "'-m', 'research_pilots.mateh.session', '--root'"
    )
    code = code.replace(
        "os.execv(cmd[0], cmd)",
        f"os.environ['PYTHONPATH'] = {str(config.ROOT)!r}\nos.execv(cmd[0], cmd)",
    )
    path.write_text(code)
    path.chmod(0o700)
    return path


if __name__ == "__main__":
    raise SystemExit(main())
