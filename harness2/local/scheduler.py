"""Cooperative GPU placement: eligibility, model-fit, topology-aware choice, replicas, waiting.

The scheduler is pure (inputs: a GPU snapshot, an allocation, a policy, live reservations and a
per-GPU memory requirement) so every rule is unit-tested with mocked GPUs.  It never
overcommits: if the estimated peak does not fit with headroom, the GPU is ineligible.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from .gpu import GpuInfo
from .locks import Reservation, unaccounted_gib


class NoPlacement(RuntimeError):
    def __init__(self, message: str, reasons: dict[str, list[str]] | None = None):
        super().__init__(message)
        self.reasons = reasons or {}


@dataclass(frozen=True)
class Policy:
    allow: tuple[str, ...] | None = None  # logical indices or UUIDs; None = all authorized
    exclude: tuple[str, ...] = ()
    manual: bool = False  # use exactly ``allow`` (in order); no automatic choice
    min_free_vram_gb: float = 0.0
    reserve_vram_gb: float = 4.0  # headroom left free on the device for others/fragmentation
    max_gpu_util: int = 50  # % (sampled max); above this the device is considered busy
    allow_shared: bool = False  # allow devices that already run other users' processes
    max_gpus_per_replica: int = 2
    memory_mode: str = "need"  # "need": claim only the estimate; "fill": up to free-reserve
    fill_cap: float = 0.92


@dataclass
class Placement:
    gpus: list[GpuInfo]
    tp: int
    pp: int
    need_gib_per_gpu: float
    gpu_memory_utilization: float
    notes: list[str] = field(default_factory=list)

    @property
    def uuids(self) -> list[str]:
        return [g.uuid for g in self.gpus]

    def to_dict(self) -> dict:
        return {
            "gpus": [
                {"index": g.index, "logical": g.logical, "uuid": g.uuid, "name": g.name,
                 "numa_node": g.numa_node, "free_gib": round(g.free_gib, 2)}
                for g in self.gpus
            ],
            "tensor_parallel_size": self.tp,
            "pipeline_parallel_size": self.pp,
            "need_gib_per_gpu": round(self.need_gib_per_gpu, 2),
            "gpu_memory_utilization": self.gpu_memory_utilization,
            "notes": self.notes,
        }


def _matches(g: GpuInfo, selectors: Iterable[str]) -> bool:
    for s in selectors:
        s = str(s).strip()
        if s.startswith(("GPU-", "MIG-")):
            if g.uuid == s or g.uuid.startswith(s):
                return True
        elif s.isdigit() and g.logical is not None and int(s) == g.logical:
            return True
    return False


def parse_ids(raw: str | None) -> tuple[str, ...] | None:
    if raw is None:
        return None
    out = tuple(t.strip() for t in raw.split(",") if t.strip())
    for t in out:
        if not (t.isdigit() or t.startswith(("GPU-", "MIG-"))):
            raise ValueError(f"GPU selector {t!r} must be a non-negative integer or a GPU UUID")
    return out


def available_gib(g: GpuInfo, policy: Policy, reservations: list[Reservation]) -> float:
    return g.free_gib - unaccounted_gib(reservations, g) - policy.reserve_vram_gb


def eligibility(
    gpus: list[GpuInfo],
    policy: Policy,
    need_gib: float,
    reservations: list[Reservation],
    me: str,
) -> dict[str, list[str]]:
    """Map uuid -> list of reasons it is NOT eligible (empty list == eligible)."""
    if policy.allow is not None and policy.exclude:
        clash = [g.logical for g in gpus if _matches(g, policy.allow) and _matches(g, policy.exclude)]
        if clash:
            raise ValueError(f"GPU(s) {clash} are both allowed and excluded")
    out: dict[str, list[str]] = {}
    for g in gpus:
        r: list[str] = []
        if not g.authorized:
            r.append(f"not authorized ({g.authorization})")
        if policy.allow is not None and not _matches(g, policy.allow):
            r.append("not in --gpus allowlist")
        if _matches(g, policy.exclude):
            r.append("excluded by --exclude-gpus")
        if g.mig_mode == "enabled":
            r.append("MIG enabled: select a MIG instance UUID through your allocation instead")
        if g.compute_mode == "Prohibited":
            r.append("compute mode Prohibited")
        foreign = g.foreign_processes(me)
        if g.compute_mode in ("Exclusive_Process", "Exclusive_Thread") and g.processes:
            r.append(f"compute mode {g.compute_mode} and already in use")
        others_excl = [x for x in reservations if x.uuid == g.uuid and x.exclusive and x.user != me]
        if others_excl:
            r.append(f"exclusively reserved by Harness² user {others_excl[0].user}")
        if foreign and not policy.allow_shared:
            who = sorted({p.user or "unknown-user" for p in foreign})
            r.append(f"in use by other user process(es) {who}; pass --allow-shared to share")
        if g.util_gpu is not None and g.util_gpu > policy.max_gpu_util:
            r.append(f"utilization {g.util_gpu}% > --max-gpu-util {policy.max_gpu_util}%")
        if g.free_gib < policy.min_free_vram_gb:
            r.append(f"free {g.free_gib:.1f} GiB < --min-free-vram-gb {policy.min_free_vram_gb}")
        avail = available_gib(g, policy, reservations)
        if avail < need_gib:
            r.append(
                f"needs {need_gib:.1f} GiB + {policy.reserve_vram_gb:.1f} GiB reserve; "
                f"only {g.free_gib:.1f} GiB free"
                + (f" ({g.free_gib - policy.reserve_vram_gb - avail:.1f} GiB held by starting "
                   "Harness² servers)" if avail < g.free_gib - policy.reserve_vram_gb - 0.05 else "")
            )
        out[g.uuid] = r
    return out


def _util_for(g: GpuInfo, need: float, policy: Policy, reservations) -> float:
    total = g.total_gib
    if policy.memory_mode == "fill":
        frac = min(policy.fill_cap, available_gib(g, policy, reservations) / total)
    else:
        frac = need / total
    # vLLM refuses to start unless util*total <= free memory at startup; round up to 0.01 but
    # never above what is actually available.
    ceiling = (g.free_gib - unaccounted_gib(reservations, g) - policy.reserve_vram_gb) / total
    frac = min(math.ceil(frac * 100) / 100, math.floor(ceiling * 100) / 100)
    return round(frac, 2)


def _rank_single(g: GpuInfo, gpus: list[GpuInfo], ok: dict[str, list[str]], need: float,
                 policy: Policy, reservations, me: str):
    partners = [p for p in gpus if p.uuid != g.uuid and p.numa_node == g.numa_node and p.numa_node is not None]
    # Fragmentation-aware: prefer a GPU whose topological partner is already unavailable, so an
    # idle same-switch pair stays free for someone who needs tensor parallelism.
    partner_idle = any(not ok[p.uuid] for p in partners)
    leftover = available_gib(g, policy, reservations) - need
    return (
        bool(g.foreign_processes(me)),
        (g.util_gpu or 0) // 10,
        partner_idle,
        round(leftover, 1),
        g.logical if g.logical is not None else g.index,
    )


def plan(
    gpus: list[GpuInfo],
    policy: Policy,
    need_for_tp: Callable[[int], float],
    *,
    reservations: list[Reservation] = (),
    me: str,
    replicas: int = 1,
    tp: int | None = None,
    pp: int = 1,
    valid_tp: Iterable[int] = (1, 2, 4, 8),
) -> list[Placement]:
    """Choose ``replicas`` disjoint placements.  ``tp=None`` = smallest TP that fits."""
    reservations = list(reservations)
    if replicas < 1:
        raise ValueError("replicas must be >= 1")
    if policy.manual:
        if not policy.allow:
            raise ValueError("manual placement requires --gpus")
        chosen = [g for s in policy.allow for g in gpus if _matches(g, (s,))]
        if len(chosen) != len(policy.allow):
            raise NoPlacement(f"manual GPUs {policy.allow} not all present/authorized here")
        n = len(chosen)
        t = tp or (n // pp)
        if t * pp * replicas != n:
            raise NoPlacement(
                f"manual placement: {n} GPU(s) cannot host {replicas} replica(s) of TP={t} x PP={pp}"
            )
        need = need_for_tp(t * pp)
        ok = eligibility(chosen, policy, need, reservations, me)
        bad = {u: r for u, r in ok.items() if r}
        if bad:
            raise NoPlacement("manual GPUs are not usable", bad)
        out = []
        for i in range(replicas):
            grp = chosen[i * t * pp:(i + 1) * t * pp]
            out.append(Placement(grp, t, pp, need, min(_util_for(g, need, policy, reservations) for g in grp),
                                 ["manual placement"]))
        return out

    tps = [tp] if tp else [t for t in valid_tp if t * pp <= policy.max_gpus_per_replica]
    last_reasons: dict[str, list[str]] = {}
    for t in tps:
        width = t * pp
        need = need_for_tp(width)
        ok = eligibility(gpus, policy, need, reservations, me)
        last_reasons = ok
        eligible = [g for g in gpus if not ok[g.uuid]]
        if len(eligible) < width * replicas:
            continue
        placements: list[Placement] = []
        pool = list(eligible)
        for _ in range(replicas):
            if width == 1:
                pool.sort(key=lambda g: _rank_single(g, gpus, ok, need, policy, reservations, me))
                grp = [pool[0]]
            else:
                grp = _best_group(pool, width, me)
            for g in grp:
                pool.remove(g)
            notes = []
            if width > 1 and len({g.numa_node for g in grp}) > 1:
                notes.append("group spans NUMA nodes / PCIe switches (no same-switch group free)")
            placements.append(
                Placement(grp, t, pp, need, min(_util_for(g, need, policy, reservations) for g in grp), notes)
            )
        return placements
    raise NoPlacement(
        f"no eligible placement for {replicas} replica(s) (tried TP={tps}, PP={pp})", last_reasons
    )


def _best_group(pool: list[GpuInfo], width: int, me: str) -> list[GpuInfo]:
    from itertools import combinations

    def key(grp):
        return (
            len({g.numa_node for g in grp}),
            sum(bool(g.foreign_processes(me)) for g in grp),
            max((g.util_gpu or 0) for g in grp) // 10,
            tuple(sorted(g.logical if g.logical is not None else g.index for g in grp)),
        )

    return list(min(combinations(pool, width), key=key))


def wait_for(
    attempt: Callable[[], list[Placement]],
    *,
    poll_seconds: float,
    timeout_seconds: float,
    on_wait: Callable[[NoPlacement, float], None] | None = None,
    sleep=time.sleep,
    clock=time.monotonic,
) -> list[Placement]:
    """Retry ``attempt`` until it returns a placement or the timeout elapses.  Holds nothing."""
    start = clock()
    while True:
        try:
            return attempt()
        except NoPlacement as exc:
            waited = clock() - start
            if waited + poll_seconds > timeout_seconds:
                raise NoPlacement(f"timed out after {waited:.0f}s: {exc}", exc.reasons) from exc
            if on_wait:
                on_wait(exc, waited)
            sleep(poll_seconds)


__all__ = ["NoPlacement", "Placement", "Policy", "eligibility", "parse_ids", "plan", "wait_for"]
