"""GPU inventory (NVML with an ``nvidia-smi`` fallback) and allocation-aware authorization.

Identity model
--------------
* ``uuid`` is the stable identity used for locks, logs and provenance.
* ``index`` is the NVML index, which equals the ``nvidia-smi`` index and PCI-bus order.
* ``logical`` is the user-facing ID: the NVML index on a workstation, but the *allocation-local*
  index (position in Slurm's ``CUDA_VISIBLE_DEVICES``) inside a Slurm job.  Slurm-local 0 is
  generally NOT physical GPU 0, and we never assume it is.

Authorization never comes from "the VRAM looks free".  Inside Slurm only the job/step GPUs are
authorized; outside Slurm an inherited ``CUDA_VISIBLE_DEVICES`` restricts the set; on a bare
workstation every visible GPU is *candidate* and the user's allow/exclude lists and the sharing
policy (scheduler.py) decide.
"""

from __future__ import annotations

import csv
import io
import os
import pwd
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Mapping

MIB = 1024**2


@dataclass
class GpuProcess:
    pid: int
    used_mib: int | None
    user: str | None = None  # None when /proc ownership is not visible (hidepid, containers)
    name: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GpuInfo:
    index: int
    uuid: str
    name: str
    total_mib: int
    used_mib: int
    free_mib: int
    util_gpu: int | None
    util_mem: int | None
    temperature_c: int | None
    pci_bus_id: str = ""
    numa_node: int | None = None
    mig_mode: str | None = None
    compute_mode: str | None = None
    processes: list[GpuProcess] = field(default_factory=list)
    logical: int | None = None
    authorized: bool = True
    authorization: str = ""

    @property
    def total_gib(self) -> float:
        return self.total_mib / 1024

    @property
    def free_gib(self) -> float:
        return self.free_mib / 1024

    def foreign_processes(self, me: str | None = None) -> list[GpuProcess]:
        me = me or _me()
        return [p for p in self.processes if p.user != me]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["processes"] = [p.to_dict() for p in self.processes]
        return d


def _me() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return str(os.getuid())


def pid_owner(pid: int) -> str | None:
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("Uid:"):
                    uid = int(line.split()[1])
                    try:
                        return pwd.getpwuid(uid).pw_name
                    except KeyError:
                        return str(uid)
    except (OSError, ValueError):
        return None
    return None


def _numa_for_bus(bus_id: str) -> int | None:
    if not bus_id:
        return None
    # NVML gives 00000000:45:00.0; sysfs uses 0000:45:00.0
    short = bus_id.lower()
    if re.match(r"^[0-9a-f]{8}:", short):
        short = short[4:]
    try:
        value = int(open(f"/sys/bus/pci/devices/{short}/numa_node").read().strip())
        return value if value >= 0 else None
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------- discovery


def _discover_nvml() -> list[GpuInfo]:
    import pynvml as N  # nvidia-ml-py

    N.nvmlInit()
    try:
        out: list[GpuInfo] = []
        for i in range(N.nvmlDeviceGetCount()):
            h = N.nvmlDeviceGetHandleByIndex(i)

            def safe(fn, *a, default=None):
                try:
                    return fn(*a)
                except N.NVMLError:
                    return default

            mem = N.nvmlDeviceGetMemoryInfo(h)
            util = safe(N.nvmlDeviceGetUtilizationRates, h)
            name = N.nvmlDeviceGetName(h)
            uuid = N.nvmlDeviceGetUUID(h)
            pci = safe(N.nvmlDeviceGetPciInfo, h)
            bus = pci.busId if pci else ""
            if isinstance(bus, bytes):
                bus = bus.decode()
            mig = safe(N.nvmlDeviceGetMigMode, h)
            procs = []
            for p in safe(N.nvmlDeviceGetComputeRunningProcesses, h, default=[]) or []:
                used = getattr(p, "usedGpuMemory", None)
                procs.append(
                    GpuProcess(int(p.pid), int(used // MIB) if used else None, pid_owner(int(p.pid)))
                )
            cmode = safe(N.nvmlDeviceGetComputeMode, h)
            out.append(
                GpuInfo(
                    index=i,
                    uuid=uuid.decode() if isinstance(uuid, bytes) else uuid,
                    name=name.decode() if isinstance(name, bytes) else name,
                    total_mib=int(mem.total // MIB),
                    used_mib=int(mem.used // MIB),
                    free_mib=int(mem.free // MIB),
                    util_gpu=int(util.gpu) if util else None,
                    util_mem=int(util.memory) if util else None,
                    temperature_c=safe(N.nvmlDeviceGetTemperature, h, N.NVML_TEMPERATURE_GPU),
                    pci_bus_id=bus,
                    numa_node=_numa_for_bus(bus),
                    mig_mode=("enabled" if mig and mig[0] else "disabled") if mig else None,
                    compute_mode={0: "Default", 1: "Exclusive_Thread", 2: "Prohibited", 3: "Exclusive_Process"}.get(cmode),
                    processes=procs,
                )
            )
        return out
    finally:
        N.nvmlShutdown()


_SMI_GPU_FIELDS = (
    "index,uuid,name,memory.total,memory.used,memory.free,utilization.gpu,"
    "utilization.memory,temperature.gpu,pci.bus_id,mig.mode.current,compute_mode"
)


def _int(v: str) -> int | None:
    v = (v or "").strip()
    m = re.match(r"^(\d+)", v)
    return int(m.group(1)) if m else None


def parse_smi(gpu_csv: str, apps_csv: str = "", owner=pid_owner) -> list[GpuInfo]:
    """Parse ``nvidia-smi --query-gpu=<_SMI_GPU_FIELDS> --format=csv,noheader,nounits`` output."""
    gpus: list[GpuInfo] = []
    for row in csv.reader(io.StringIO(gpu_csv)):
        if not row or not row[0].strip().isdigit():
            continue
        r = [c.strip() for c in row] + [""] * 12
        bus = r[9]
        gpus.append(
            GpuInfo(
                index=int(r[0]),
                uuid=r[1],
                name=r[2],
                total_mib=_int(r[3]) or 0,
                used_mib=_int(r[4]) or 0,
                free_mib=_int(r[5]) or 0,
                util_gpu=_int(r[6]),
                util_mem=_int(r[7]),
                temperature_c=_int(r[8]),
                pci_bus_id=bus,
                numa_node=_numa_for_bus(bus),
                mig_mode=(r[10].lower() or None) if r[10] not in ("[N/A]", "N/A") else None,
                compute_mode=r[11] or None,
            )
        )
    by_uuid = {g.uuid: g for g in gpus}
    for row in csv.reader(io.StringIO(apps_csv)):
        if len(row) < 3 or not row[1].strip().isdigit():
            continue
        uuid, pid, name = row[0].strip(), int(row[1]), row[2].strip()
        used = _int(row[3]) if len(row) > 3 else None
        if uuid in by_uuid:
            by_uuid[uuid].processes.append(GpuProcess(pid, used, owner(pid), name))
    return gpus


def _discover_smi() -> list[GpuInfo]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        raise RuntimeError("no NVIDIA GPUs discoverable: neither NVML (nvidia-ml-py) nor nvidia-smi")
    q = subprocess.run(
        [smi, f"--query-gpu={_SMI_GPU_FIELDS}", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=30, check=True,
    ).stdout
    a = subprocess.run(
        [smi, "--query-compute-apps=gpu_uuid,pid,process_name,used_memory",
         "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=30,
    ).stdout
    return parse_smi(q, a)


def discover(prefer: str = "auto") -> tuple[list[GpuInfo], str]:
    """Return (gpus, backend).  Never raises for NVML problems if nvidia-smi works."""
    if prefer in ("auto", "nvml"):
        try:
            return _discover_nvml(), "nvml"
        except Exception as exc:  # ImportError, NVMLError, driver mismatch...
            if prefer == "nvml":
                raise RuntimeError(f"NVML discovery failed: {exc}") from exc
    return _discover_smi(), "nvidia-smi"


# --------------------------------------------------------------------------- authorization


@dataclass(frozen=True)
class Allocation:
    kind: str  # "workstation" | "cuda_visible_devices" | "slurm"
    visible_tokens: tuple[str, ...]  # CUDA_VISIBLE_DEVICES tokens (index or UUID), in order
    job_gpus: tuple[str, ...] = ()  # SLURM_STEP_GPUS / SLURM_JOB_GPUS physical IDs
    job_id: str | None = None
    nodelist: str | None = None
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _split(v: str | None) -> tuple[str, ...]:
    return tuple(t.strip() for t in (v or "").split(",") if t.strip())


def detect_allocation(env: Mapping[str, str] = os.environ) -> Allocation:
    cvd = env.get("CUDA_VISIBLE_DEVICES")
    if env.get("SLURM_JOB_ID"):
        job_gpus = _split(env.get("SLURM_STEP_GPUS") or env.get("SLURM_JOB_GPUS"))
        return Allocation(
            "slurm",
            _split(cvd) if cvd is not None else (),
            job_gpus,
            env.get("SLURM_JOB_ID"),
            env.get("SLURM_JOB_NODELIST") or env.get("SLURM_NODELIST"),
            note="" if (cvd or job_gpus) else "Slurm job has no GPU allocation (no --gres/--gpus)",
        )
    if cvd is not None:
        return Allocation("cuda_visible_devices", _split(cvd))
    return Allocation("workstation", ())


def authorize(gpus: list[GpuInfo], alloc: Allocation) -> list[GpuInfo]:
    """Mark ``authorized``/``logical`` on each GPU per the allocation.  Pure; unit-tested."""
    by_index = {str(g.index): g for g in gpus}
    by_uuid = {g.uuid: g for g in gpus}

    def lookup(tok: str) -> GpuInfo | None:
        if tok.startswith(("GPU-", "MIG-")):
            return by_uuid.get(tok) or next(
                (g for g in gpus if g.uuid.startswith(tok)), None  # CUDA accepts UUID prefixes
            )
        return by_index.get(tok)

    for g in gpus:
        g.authorized, g.logical, g.authorization = False, None, "not in allocation"

    if alloc.kind == "workstation":
        for g in gpus:
            g.authorized, g.logical, g.authorization = True, g.index, "workstation (policy-gated)"
        return gpus

    if alloc.kind == "slurm":
        if not alloc.visible_tokens and not alloc.job_gpus:
            for g in gpus:
                g.authorization = alloc.note
            return gpus
        if alloc.job_gpus and len(gpus) == len(alloc.job_gpus) and (
            not alloc.visible_tokens or len(alloc.visible_tokens) == len(gpus)
        ):
            # cgroup-constrained node: NVML only sees the allocated devices, in bus order,
            # and Slurm's CUDA_VISIBLE_DEVICES enumerates them 0..n-1 in the same order.
            for pos, g in enumerate(sorted(gpus, key=lambda x: x.index)):
                g.authorized, g.logical = True, pos
                g.authorization = f"slurm job {alloc.job_id} (cgroup-visible)"
            return gpus
        if alloc.job_gpus:
            physical = [lookup(t) for t in alloc.job_gpus]
            if any(p is None for p in physical):
                raise RuntimeError(
                    f"cannot map SLURM GPUs {alloc.job_gpus} onto discovered devices; refusing"
                )
            for pos, g in enumerate(physical):
                g.authorized, g.logical = True, pos
                g.authorization = f"slurm job {alloc.job_id} (SLURM_*_GPUS={g.index})"
            return gpus
        # Only CUDA_VISIBLE_DEVICES: tokens are physical if NVML sees more devices than tokens.
        tokens = alloc.visible_tokens

    else:
        tokens = alloc.visible_tokens

    for pos, tok in enumerate(tokens):
        g = lookup(tok)
        if g is None:
            if alloc.kind == "slurm" and len(gpus) == len(tokens):
                g = sorted(gpus, key=lambda x: x.index)[pos]
            else:
                raise RuntimeError(f"CUDA_VISIBLE_DEVICES token {tok!r} matches no discovered GPU")
        g.authorized, g.logical = True, pos
        g.authorization = f"{alloc.kind} ({tok})"
    return gpus


def inventory(env: Mapping[str, str] = os.environ, prefer: str = "auto") -> dict:
    gpus, backend = discover(prefer)
    alloc = detect_allocation(env)
    authorize(gpus, alloc)
    return {"backend": backend, "allocation": alloc, "gpus": gpus, "user": _me()}


def cuda_visible_for(selected: list[GpuInfo], alloc: Allocation) -> str:
    """The CUDA_VISIBLE_DEVICES value to hand the server (always paired with
    CUDA_DEVICE_ORDER=PCI_BUS_ID).  Inside an allocation we re-use the allocation's own tokens
    so we never widen visibility; on a workstation we pass NVML (= PCI bus) indices."""
    if alloc.kind == "workstation":
        return ",".join(str(g.index) for g in selected)
    if alloc.visible_tokens:
        return ",".join(alloc.visible_tokens[g.logical] for g in selected)
    return ",".join(str(g.logical) for g in selected)


__all__ = [
    "Allocation", "GpuInfo", "GpuProcess", "authorize", "cuda_visible_for",
    "detect_allocation", "discover", "inventory", "parse_smi",
]
