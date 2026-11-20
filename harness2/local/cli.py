"""``harness2-gpu`` (discovery/selection) and ``harness2-qwen`` (serving) command lines.

GPU IDs: on a workstation ``--gpus 0,2,3`` are nvidia-smi/NVML (PCI-bus) indices.  Inside a
Slurm job they are allocation-local indices (position in the job's CUDA_VISIBLE_DEVICES).
UUIDs (``GPU-...``) are accepted everywhere and are always unambiguous.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import sys
import time
from pathlib import Path

from . import catalog
from . import gpu as G
from . import scheduler as SCH
from .locks import LockDir

EXIT_NO_GPU = 3
EXIT_CANCELLED = 130


def _root() -> Path:
    return Path(os.environ.get("H2Q_ROOT") or f"/scratch/{os.environ.get('USER', 'user')}/harness2-qwen")


# ------------------------------------------------------------------ placement plumbing


def add_placement_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("model sizing")
    g.add_argument("--model", default=os.environ.get("H2Q_MODEL", catalog.PRIMARY_MODEL),
                   choices=sorted(catalog.CATALOG))
    g.add_argument("--max-model-len", type=int, default=int(os.environ.get("H2Q_MAX_MODEL_LEN", 32768)))
    g.add_argument("--max-num-seqs", type=int, default=int(os.environ.get("H2Q_MAX_NUM_SEQS", 4)))
    g.add_argument("--kv-cache-dtype", default=os.environ.get("H2Q_KV_CACHE_DTYPE", "auto"),
                   choices=("auto", "fp8", "fp8_e4m3", "fp8_e5m2"))
    g.add_argument("--kv-tokens", type=int, help="KV budget in tokens (default: derived)")
    g.add_argument("--safety-gib", type=float, default=1.5)
    g.add_argument("--enforce-eager", action="store_true")
    s = p.add_argument_group("GPU selection")
    s.add_argument("--mode", choices=("auto", "manual"), default="auto")
    s.add_argument("--gpus", help="allowlist: logical indices and/or UUIDs, e.g. 0,2,3")
    s.add_argument("--exclude-gpus", default=os.environ.get("H2Q_EXCLUDE_GPUS", ""))
    s.add_argument("--min-free-vram-gb", type=float, default=0.0)
    s.add_argument("--reserve-vram-gb", type=float, default=float(os.environ.get("H2Q_RESERVE_VRAM_GB", 2.0)),
                   help="headroom left free on each chosen GPU (default 2; raise on busy shared hosts)")
    s.add_argument("--max-gpu-util", type=int, default=50)
    s.add_argument("--allow-shared", action="store_true",
                   help="permit GPUs already running other users' processes")
    s.add_argument("--max-gpus-per-replica", type=int, default=2)
    s.add_argument("--tp", type=int, help="tensor parallel size (default: smallest that fits)")
    s.add_argument("--pp", type=int, default=1, help="pipeline parallel size")
    s.add_argument("--replicas", type=int, default=1)
    s.add_argument("--memory-mode", choices=("need", "fill"), default="need")
    s.add_argument("--util-samples", type=int, default=3)
    s.add_argument("--util-interval", type=float, default=1.0)
    s.add_argument("--wait", action="store_true", help="wait (holding nothing) for a placement")
    s.add_argument("--poll-seconds", type=float, default=30)
    s.add_argument("--timeout-seconds", type=float, default=1800)
    s.add_argument("--lock-dir", type=Path, default=None)


def policy_from(args) -> SCH.Policy:
    allow = SCH.parse_ids(args.gpus)
    exclude = SCH.parse_ids(args.exclude_gpus) or ()
    if args.mode == "manual" and not allow:
        raise SystemExit("--mode manual requires --gpus")
    return SCH.Policy(
        allow=allow, exclude=exclude, manual=args.mode == "manual",
        min_free_vram_gb=args.min_free_vram_gb, reserve_vram_gb=args.reserve_vram_gb,
        max_gpu_util=args.max_gpu_util, allow_shared=args.allow_shared,
        max_gpus_per_replica=args.max_gpus_per_replica, memory_mode=args.memory_mode,
    )


def need_fn(args):
    entry = catalog.get(args.model)

    def need(width: int) -> float:
        tp = width // args.pp
        return catalog.estimate(
            entry, max_model_len=args.max_model_len, max_num_seqs=args.max_num_seqs, tp=tp,
            pp=args.pp, kv_cache_dtype=args.kv_cache_dtype, kv_tokens=args.kv_tokens,
            safety_gib=args.safety_gib, enforce_eager=args.enforce_eager,
        ).total_gib_per_gpu

    return entry, need


def snapshot(args) -> dict:
    """Inventory with utilization = max over a few samples (avoid one idle instant)."""
    inv = G.inventory()
    for _ in range(max(0, args.util_samples - 1)):
        time.sleep(args.util_interval)
        again = {g.uuid: g for g in G.discover()[0]}
        for g in inv["gpus"]:
            o = again.get(g.uuid)
            if o is not None:
                g.util_gpu = max(g.util_gpu or 0, o.util_gpu or 0)
                g.free_mib = min(g.free_mib, o.free_mib)
                known = {p.pid for p in g.processes}
                g.processes += [p for p in o.processes if p.pid not in known]
    return inv


def compute_plan(args, *, verbose=True):
    entry, need = need_fn(args)
    policy = policy_from(args)
    lockdir = LockDir(args.lock_dir) if args.lock_dir else LockDir()
    valid_tp = [t for t in (1, 2, 4, 8) if 32 % t == 0]

    def attempt():
        inv = snapshot(args)
        with lockdir.mutex():
            res = lockdir.live()
        placements = SCH.plan(inv["gpus"], policy, need, reservations=res, me=inv["user"],
                              replicas=args.replicas, tp=args.tp, pp=args.pp, valid_tp=valid_tp)
        return inv, placements

    if not args.wait:
        try:
            return entry, policy, lockdir, *attempt()
        except SCH.NoPlacement as exc:
            _explain(exc)
            raise SystemExit(EXIT_NO_GPU)

    holder = {}

    def attempt_wait():
        inv, pl = attempt()
        holder["inv"] = inv
        return pl

    def on_wait(exc, waited):
        print(f"[wait {waited:5.0f}s] no eligible placement yet: {exc}", file=sys.stderr, flush=True)

    def cancel(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, cancel)
    try:
        pl = SCH.wait_for(attempt_wait, poll_seconds=args.poll_seconds,
                          timeout_seconds=args.timeout_seconds, on_wait=on_wait)
    except SCH.NoPlacement as exc:
        _explain(exc)
        raise SystemExit(EXIT_NO_GPU)
    except KeyboardInterrupt:
        print("cancelled while waiting; nothing was reserved", file=sys.stderr)
        raise SystemExit(EXIT_CANCELLED)
    return entry, policy, lockdir, holder["inv"], pl


def _explain(exc: SCH.NoPlacement) -> None:
    print(f"NO_ELIGIBLE_GPU: {exc}", file=sys.stderr)
    for uuid, reasons in exc.reasons.items():
        print(f"  {uuid}: {'; '.join(reasons) or 'eligible'}", file=sys.stderr)


# ------------------------------------------------------------------ harness2-gpu


def cmd_status(args) -> int:
    inv = snapshot(args) if args.util_samples > 1 else G.inventory()
    entry, need = need_fn(args)
    policy = policy_from(args)
    lockdir = LockDir(args.lock_dir) if args.lock_dir else LockDir()
    res = lockdir.live(purge_own_stale=False)
    need1 = need(1)
    reasons = SCH.eligibility(inv["gpus"], policy, need1, res, inv["user"])
    rows = []
    for g in inv["gpus"]:
        rows.append({**g.to_dict(), "eligible_for_tp1": not reasons[g.uuid], "reasons": reasons[g.uuid],
                     "framework_reservations": [r.to_dict() for r in res if r.uuid == g.uuid]})
    if args.json:
        print(json.dumps({"backend": inv["backend"], "allocation": inv["allocation"].to_dict(),
                          "model": entry.key, "need_gib_tp1": round(need1, 2), "gpus": rows}, indent=2))
        return 0
    a = inv["allocation"]
    print(f"backend={inv['backend']} allocation={a.kind}"
          + (f" job={a.job_id} nodes={a.nodelist} job_gpus={','.join(a.job_gpus)}" if a.kind == "slurm" else "")
          + (f" CUDA_VISIBLE_DEVICES={','.join(a.visible_tokens)}" if a.visible_tokens else ""))
    print(f"model={entry.key} need/GPU at TP=1: {need1:.1f} GiB (+{policy.reserve_vram_gb} GiB reserve)")
    print(f"{'id':>3} {'phys':>4} {'uuid':40} {'name':12} {'free/total GiB':>15} {'util':>5} {'temp':>5} {'procs':>5}  eligibility")
    for g, r in zip(inv["gpus"], rows):
        owners = sorted({p.user or '?' for p in g.processes})
        print(f"{'-' if g.logical is None else g.logical:>3} {g.index:>4} {g.uuid:40} {g.name[-12:]:12} "
              f"{g.free_gib:6.1f}/{g.total_gib:6.1f}  {('-' if g.util_gpu is None else g.util_gpu):>4}% "
              f"{('-' if g.temperature_c is None else g.temperature_c):>4}C {len(g.processes):>5}  "
              + ("ELIGIBLE" if r["eligible_for_tp1"] else "no: " + "; ".join(r["reasons"]))
              + (f"  users={owners}" if owners else "")
              + (f"  reserved_by={[x['user'] + ':' + x['purpose'] for x in r['framework_reservations']]}"
                 if r["framework_reservations"] else ""))
    return 0


def cmd_select(args) -> int:
    entry, policy, _lockdir, inv, placements = compute_plan(args)
    out = {
        "model": entry.key, "served_name": entry.served_name, "allocation": inv["allocation"].to_dict(),
        "policy": {k: v for k, v in policy.__dict__.items()},
        "replicas": [
            {**p.to_dict(), "cuda_visible_devices": G.cuda_visible_for(p.gpus, inv["allocation"])}
            for p in placements
        ],
    }
    if args.shell:
        for i, p in enumerate(out["replicas"]):
            print(f"H2Q_REPLICA_{i}_CUDA_VISIBLE_DEVICES={shlex.quote(p['cuda_visible_devices'])}")
            print(f"H2Q_REPLICA_{i}_UUIDS={shlex.quote(','.join(g['uuid'] for g in p['gpus']))}")
            print(f"H2Q_REPLICA_{i}_TP={p['tensor_parallel_size']}")
            print(f"H2Q_REPLICA_{i}_GPU_MEMORY_UTILIZATION={p['gpu_memory_utilization']}")
        print(f"H2Q_REPLICAS={len(out['replicas'])}")
    else:
        print(json.dumps(out, indent=2))
    return 0


# ------------------------------------------------------------------ harness2-qwen serving


def cmd_serve(args) -> int:
    from . import server as S

    S.check_bind_host(args.host, allow_private=args.allow_private_bind)
    entry, policy, lockdir, inv, placements = compute_plan(args)
    model_path = Path(args.model_path or (_root() / "models" / entry.key))
    venv = Path(args.venv or os.environ.get("H2Q_VENV") or (_root() / "venv"))
    started = []
    try:
        for i, pl in enumerate(placements):
            name = args.name if len(placements) == 1 else f"{args.name}-{i}"
            port = args.port + i
            if not S.port_free(args.host, port):
                if args.auto_port:
                    port = S.find_free_port(args.host, port + 1)
                else:
                    raise RuntimeError(f"PORT_CONFLICT: {args.host}:{port} is in use (use --port or --auto-port)")
            cvd = G.cuda_visible_for(pl.gpus, inv["allocation"])
            est = catalog.estimate(entry, max_model_len=args.max_model_len, max_num_seqs=args.max_num_seqs,
                                   tp=pl.tp, pp=pl.pp, kv_cache_dtype=args.kv_cache_dtype,
                                   kv_tokens=args.kv_tokens, safety_gib=args.safety_gib,
                                   enforce_eager=args.enforce_eager).to_dict()
            print(f"[{name}] GPUs {[(g.logical, g.index, g.uuid) for g in pl.gpus]} TP={pl.tp} PP={pl.pp} "
                  f"gpu_memory_utilization={pl.gpu_memory_utilization} est/GPU={pl.need_gib_per_gpu:.1f} GiB "
                  f"CUDA_VISIBLE_DEVICES={cvd} port={port}", flush=True)
            st, cmd = S.launch(
                name=name, entry=entry, model_path=model_path, venv=venv, placement=pl,
                cuda_visible=cvd, host=args.host, port=port, max_model_len=args.max_model_len,
                max_num_seqs=args.max_num_seqs, kv_cache_dtype=args.kv_cache_dtype,
                prefix_caching=not args.no_prefix_caching, enforce_eager=args.enforce_eager,
                log_dir=Path(args.log_dir or (_root() / "logs")), lock_dir=lockdir,
                exclusive=args.exclusive, memory_estimate=est, extra=args.vllm_arg,
                dry_run=args.dry_run, distributed_backend=args.distributed_backend,
            )
            if args.dry_run:
                print("DRY RUN:", " ".join(shlex.quote(c) for c in cmd))
                continue
            started.append(st)
            print(f"[{name}] pid={st.pid} log={st.log_path}", flush=True)
        if args.dry_run or not args.wait_ready:
            return 0
        for st in started:
            t0 = time.monotonic()
            h = S.wait_ready(st, timeout=args.load_timeout, lock_dir=lockdir,
                             progress=lambda h: print(f"  waiting for {st.name}... {h.get('error', '')[:80]}", flush=True))
            print(f"[{st.name}] READY in {time.monotonic() - t0:.0f}s: {st.base_url} models={h['models']}", flush=True)
        return 0
    except BaseException as exc:
        for st in started:
            print(f"cleanup: {S.stop(st.name, lock_dir=lockdir)}", file=sys.stderr)
        if isinstance(exc, (RuntimeError, TimeoutError, FileNotFoundError)):
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        raise


def cmd_wait(args) -> int:
    from . import server as S

    st = S.load_state(args.name)
    h = S.wait_ready(st, timeout=args.timeout, lock_dir=LockDir())
    print(json.dumps(h))
    return 0


def cmd_server_status(args) -> int:
    from . import server as S

    rows = []
    for st in S.list_states():
        if args.name and st.name != args.name:
            continue
        alive, why = S.owned_and_alive(st)
        h = S.health(st) if alive else {"healthy": False}
        rows.append({**st.public(), "alive": alive, "why": why, "healthy": h.get("healthy"),
                     "models": h.get("models")})
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            print(f"{r['name']:20s} {'HEALTHY' if r['healthy'] else ('ALIVE' if r['alive'] else 'DOWN'):8s} "
                  f"{r['served_name']:34s} {r['base_url']:28s} pid={r['pid']} GPUs={r['gpu_indices']} "
                  f"TP={r['tp']} status={r['status']} ({r['why']})")
        if not rows:
            print("no Harness² local servers recorded")
    return 0


def cmd_stop(args) -> int:
    from . import server as S

    names = [s.name for s in S.list_states()] if args.all else [args.name]
    if not names or names == [None]:
        print("nothing to stop")
        return 0
    for n in names:
        print(S.stop(n, lock_dir=LockDir(), grace=args.grace))
    return 0


def cmd_env(args) -> int:
    """Print export lines for clients of a server or gateway (never hosted endpoints)."""
    from . import server as S

    st = S.load_state(args.name)
    lines = {"LOCAL_QWEN_BASE_URL": st.base_url, "LOCAL_QWEN_MODEL": st.served_name,
             "LOCAL_QWEN_BACKEND": "vllm", "LOCAL_QWEN_MAX_MODEL_LEN": str(st.max_model_len)}
    if args.with_key:
        lines["LOCAL_QWEN_API_KEY"] = st.api_key
    for k, v in lines.items():
        print(f"export {k}={shlex.quote(v)}")
    return 0


def cmd_model_info(args) -> int:
    entry = catalog.get(args.model)
    if args.shell:
        print(f"REPO={shlex.quote(entry.repo)}")
        print(f"REVISION={shlex.quote(entry.revision)}")
        print(f"WEIGHT_GB={entry.weight_bytes / 1e9:.1f}")
        print(f"SERVED_NAME={shlex.quote(entry.served_name)}")
        return 0
    print(json.dumps(entry.to_dict(), indent=2))
    return 0


def cmd_models(args) -> int:
    if args.json:
        print(json.dumps([e.to_dict() for e in catalog.CATALOG.values()], indent=2))
        return 0
    for e in catalog.CATALOG.values():
        flag = "*" if e.key == catalog.PRIMARY_MODEL else " "
        print(f"{flag} {e.key:28s} {e.repo:40s} {e.quantization:12s} {e.weight_gib:5.1f} GiB "
              f"ctx={e.max_context:<7d} tool_parser={e.tool_parser}"
              + (f" reasoning={e.reasoning_parser}" if e.reasoning_parser else ""))
    return 0


def cmd_gateway(args) -> int:
    from . import gateway

    return gateway.main(args.rest)


def cmd_smoke(args) -> int:
    from . import smoke

    return smoke.main(args.rest)


def build_gpu_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="harness2-gpu", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="inventory + eligibility for a model")
    add_placement_args(s)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status, util_samples=1)
    s = sub.add_parser("select", help="choose GPUs (no launch)")
    add_placement_args(s)
    s.add_argument("--shell", action="store_true", help="print shell assignments")
    s.set_defaults(fn=cmd_select)
    return p


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="harness2-qwen", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("models", help="list the pinned model catalog")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_models)
    s = sub.add_parser("model-info")
    s.add_argument("--model", default=catalog.PRIMARY_MODEL)
    s.add_argument("--shell", action="store_true")
    s.set_defaults(fn=cmd_model_info)
    s = sub.add_parser("serve", help="select GPUs and start vLLM server(s)")
    add_placement_args(s)
    s.add_argument("--name", default="qwen")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--allow-private-bind", action="store_true")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--auto-port", action="store_true")
    s.add_argument("--model-path")
    s.add_argument("--venv")
    s.add_argument("--log-dir")
    s.add_argument("--no-prefix-caching", action="store_true")
    s.add_argument("--exclusive", action="store_true", help="advisory exclusive reservation")
    s.add_argument("--distributed-backend", choices=("mp", "ray"))
    s.add_argument("--vllm-arg", action="append", default=[], help="extra vLLM flag (repeatable)")
    s.add_argument("--wait-ready", action="store_true")
    s.add_argument("--load-timeout", type=float, default=1200)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("wait", help="wait until a server is healthy")
    s.add_argument("--name", default="qwen")
    s.add_argument("--timeout", type=float, default=1200)
    s.set_defaults(fn=cmd_wait)
    s = sub.add_parser("status", help="Harness²-launched servers")
    s.add_argument("--name")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_server_status)
    s = sub.add_parser("stop", help="stop servers THIS user launched through Harness²")
    s.add_argument("--name", default="qwen")
    s.add_argument("--all", action="store_true")
    s.add_argument("--grace", type=float, default=60)
    s.set_defaults(fn=cmd_stop)
    s = sub.add_parser("env", help="print LOCAL_QWEN_* exports for a server")
    s.add_argument("--name", default="qwen")
    s.add_argument("--with-key", action="store_true")
    s.set_defaults(fn=cmd_env)
    s = sub.add_parser("gateway", help="local-only gateway (see --help after --)", add_help=False)
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s.set_defaults(fn=cmd_gateway)
    s = sub.add_parser("smoke", help="tool-calling smoke test", add_help=False)
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s.set_defaults(fn=cmd_smoke)
    for name, gp in (("gpu-status", "status"), ("gpu-select", "select")):
        s = sub.add_parser(name, help=f"alias of harness2-gpu {gp}")
        add_placement_args(s)
        s.add_argument("--json", action="store_true")
        s.add_argument("--shell", action="store_true")
        s.set_defaults(fn=cmd_status if gp == "status" else cmd_select)
    return p


def gpu_main(argv: list[str] | None = None) -> int:
    args = build_gpu_parser().parse_args(argv)
    return int(args.fn(args) or 0)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    passthrough = {"gateway": "gateway", "smoke": "smoke", "bench": "bench", "demo-live": "demo_live",
                   "audit": "audit", "slurm-submit": "slurm"}
    if argv and argv[0] in passthrough:  # forward every option verbatim
        import importlib

        mod = passthrough[argv[0]]
        return importlib.import_module(f".{mod}", __package__).main(argv[1:])
    args = build_parser().parse_args(argv)
    return int(args.fn(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
