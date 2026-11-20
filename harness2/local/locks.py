"""Cooperative, advisory GPU reservations for processes launched through this framework.

These locks coordinate *Harness² launchers only*.  They are not a global scheduler: processes
started by other users or tools outside this framework never see them, so the scheduler still
reads live NVML occupancy every time.  Slurm/cgroups, MIG and MPS remain the authoritative
mechanisms on clusters.

Layout: ``<lock_dir>/<uuid>__<user>__<host>__<pid>.json`` plus ``<lock_dir>/.mutex`` (flock).
The default directory is ``/tmp/harness2-gpu-locks`` (mode 1777, sticky) so cooperating users on
one workstation see each other's reservations, but nobody can delete another user's file.
A lock is *stale* only when it is provably dead: same host and boot, and the PID is gone or its
start time no longer matches.  Locks from other hosts are never considered stale.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import socket
import time
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_LOCK_DIR = Path(os.environ.get("HARNESS2_GPU_LOCK_DIR", "/tmp/harness2-gpu-locks"))


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return "unknown"


def pid_start_ticks(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        # field 22 (starttime); comm may contain spaces/parens, so split after the last ')'
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


@dataclass
class Reservation:
    uuid: str
    user: str
    host: str
    boot_id: str
    pid: int
    pid_start: int | None
    pgid: int | None
    reserved_gib: float
    exclusive: bool
    purpose: str
    created: float
    state: str = "starting"  # starting -> running

    @property
    def filename(self) -> str:
        return f"{self.uuid}__{self.user}__{self.host}__{self.pid}.json"

    def to_dict(self) -> dict:
        return asdict(self)


def _me() -> str:
    import pwd

    return pwd.getpwuid(os.getuid()).pw_name


def is_stale(r: Reservation, *, host: str | None = None, boot: str | None = None) -> bool:
    if r.host != (host or socket.gethostname()):
        return False
    if r.boot_id != (boot or boot_id()):
        return True
    start = pid_start_ticks(r.pid)
    return start is None or (r.pid_start is not None and start != r.pid_start)


class LockDir:
    def __init__(self, path: Path = DEFAULT_LOCK_DIR):
        self.path = Path(path)

    def _ensure(self) -> None:
        if not self.path.exists():
            self.path.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(PermissionError):
                os.chmod(self.path, 0o1777)
        mutex = self.path / ".mutex"
        if not mutex.exists():
            fd = os.open(mutex, os.O_CREAT | os.O_RDWR, 0o666)
            os.close(fd)
            with contextlib.suppress(PermissionError):
                os.chmod(mutex, 0o666)

    @contextlib.contextmanager
    def mutex(self, timeout: float = 30.0):
        self._ensure()
        fd = os.open(self.path / ".mutex", os.O_RDWR)
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"GPU lock mutex busy for {timeout}s: {self.path}")
                    time.sleep(0.1)
            yield
        finally:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def read_all(self) -> list[tuple[Path, Reservation]]:
        out = []
        if not self.path.is_dir():
            return out
        for p in sorted(self.path.glob("*.json")):
            try:
                out.append((p, Reservation(**json.loads(p.read_text()))))
            except (OSError, ValueError, TypeError):
                continue  # unreadable/foreign/corrupt: ignored, never deleted
        return out

    def live(self, *, purge_own_stale: bool = True) -> list[Reservation]:
        me = _me()
        live = []
        for p, r in self.read_all():
            if is_stale(r):
                if purge_own_stale and r.user == me:
                    with contextlib.suppress(OSError):
                        p.unlink()
                continue
            live.append(r)
        return live

    def write(self, r: Reservation) -> Path:
        self._ensure()
        p = self.path / r.filename
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(r.to_dict(), indent=2))
        os.chmod(tmp, 0o644)
        os.replace(tmp, p)
        return p

    def release(self, *, pid: int | None = None, uuids: set[str] | None = None) -> int:
        me = _me()
        n = 0
        for p, r in self.read_all():
            if r.user != me or (pid is not None and r.pid != pid):
                continue
            if uuids is not None and r.uuid not in uuids:
                continue
            with contextlib.suppress(OSError):
                p.unlink()
                n += 1
        return n

    def mark_running(self, pid: int) -> None:
        me = _me()
        for p, r in self.read_all():
            if r.user == me and r.pid == pid:
                r.state = "running"
                self.write(r)


def make_reservation(
    uuid: str, *, pid: int, reserved_gib: float, exclusive: bool, purpose: str
) -> Reservation:
    try:
        pgid = os.getpgid(pid)
    except OSError:
        pgid = None
    return Reservation(
        uuid=uuid,
        user=_me(),
        host=socket.gethostname(),
        boot_id=boot_id(),
        pid=pid,
        pid_start=pid_start_ticks(pid),
        pgid=pgid,
        reserved_gib=round(float(reserved_gib), 3),
        exclusive=exclusive,
        purpose=purpose,
        created=time.time(),
    )


def unaccounted_gib(reservations: list[Reservation], gpu) -> float:
    """Memory reserved on ``gpu`` by live framework locks that NVML does not yet show as used
    by those reservations' process groups (i.e. servers still loading)."""
    total = 0.0
    for r in reservations:
        if r.uuid != gpu.uuid:
            continue
        seen = 0.0
        for proc in gpu.processes:
            try:
                same = r.pgid is not None and os.getpgid(proc.pid) == r.pgid
            except OSError:
                same = False
            if same or proc.pid == r.pid:
                seen += (proc.used_mib or 0) / 1024
        total += max(0.0, r.reserved_gib - seen)
    return total


__all__ = ["LockDir", "Reservation", "is_stale", "make_reservation", "unaccounted_gib"]
