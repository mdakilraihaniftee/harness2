"""Resumable natural collection using original Harness² scheduling and local-only model routes."""

from __future__ import annotations

import argparse
import fcntl
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

from harness2 import config
from harness2.core.proposer import Proposer
from harness2.core.schedule import mode_token, run_domain
from harness2.local import provenance as local_provenance
from harness2.local.catalog import CATALOG
from harness2.local.locks import boot_id, pid_start_ticks
from harness2.local.taskqueue import TaskFailure, TaskQueue
from harness2.model_config import resolve_run_model_config

from .adapter import LocalBenchmarkAdapter
from .cohort import verify
from .config import Settings, run_identity
from .io import digest, files, load, save
from .measurement import freeze
from .protocol import assert_context_safe, prompt_record
from .session import install_wrapper


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=10)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def gateway_get(path, endpoint):
    c = UnixHTTP(path)
    try:
        c.request("GET", endpoint)
        r = c.getresponse()
        data = json.loads(r.read())
        if r.status != 200:
            raise RuntimeError(f"local gateway status {r.status}")
        return data
    finally:
        c.close()


def preflight(sock, settings):
    models = resolve_run_model_config(profile=settings.profile, local_only=True)
    payload = gateway_get(sock, "/v1/models")
    expected = CATALOG["qwen3-coder-30b-a3b-fp8"]
    if {d["id"] for d in payload.get("data", [])} != {expected.served_name}:
        raise RuntimeError("MODEL_RUNTIME_ERROR: wrong served model")
    serving = local_provenance.serving_record()
    for replica in serving["replicas"]:
        replica.pop("command", None)
    matched = [r for r in serving["replicas"] if r["served_name"] == expected.served_name]
    if not matched or any(r["revision"] != expected.revision for r in matched):
        raise RuntimeError("MODEL_RUNTIME_ERROR: pinned revision not confirmed")
    allow = set(settings.gpu_allowlist.split(",")) - {""}
    exclude = set(settings.exclude_gpus.split(",")) - {""}
    # Check actual gateway upstreams, not merely any local server with the same model.
    ready = load(Path(sock).parent / "ready.json")
    upstreams = set(ready["upstreams"])
    matched = [r for r in matched if r["server"] in upstreams]
    if len(matched) != len(upstreams):
        raise RuntimeError("gateway upstream identity unavailable")
    for replica in matched:
        for gpu in replica["gpus"]:
            ids = {str(gpu["index"]), gpu["uuid"]}
            if ids & exclude or (allow and not ids & allow):
                raise RuntimeError("GPU restriction violated by persistent gateway")
    stats = gateway_get(sock, "/gateway/stats")
    cap = stats.get("max_concurrent_requests")
    if cap is None or cap > settings.max_model_requests:
        raise RuntimeError(
            "local gateway must advertise max_concurrent_requests <= requested max-model-requests; "
            "start a dedicated gateway with H2Q_GATEWAY_MAX_REQUESTS set before collection"
        )
    return models, {
        "models": payload,
        "servers": matched,
        "gateway_stats": stats,
    }


class ResearchProposer(Proposer):
    def __init__(self, *args, settings, records, **kwargs):
        super().__init__(*args, **kwargs)
        self.settings, self.records = settings, records

    def call(self, mission, context_dir=None, label="", **kwargs):
        # Signature matches core; stage budget changes only for composers.
        assert_context_safe(context_dir)
        compose = label.startswith("agg") or bool(re.match(r"c\d+\.", label))
        effective, record = prompt_record(
            mission, self.settings.protocol if compose else "original"
        )
        source_spec = self.spec
        channel = replace(
            source_spec, steps=self.settings.composer_steps if compose else source_spec.steps
        )
        call = Proposer(channel, audit_dir=self.audit_dir, attempts=self.attempts)
        context_hash = digest(files(Path(context_dir)))
        snapshot = None
        if self.audit_dir:
            snapshot = (
                Path(self.audit_dir).parent / "frozen_contexts" / f"{label}-{context_hash[:16]}"
            )
            if not snapshot.exists():
                freeze(Path(context_dir), snapshot)
        base_env = call.env
        call.env = lambda: {**base_env(), "MATEH_SESSION_LABEL": label}
        try:
            reply = call.call(effective, context_dir, label, **kwargs)
        finally:
            self._calls.extend(call._calls)
            self.records.append(
                {
                    "label": label,
                    "compose": compose,
                    "context_hash": context_hash,
                    "frozen_context": str(snapshot) if snapshot else None,
                    "usage": call._calls[-1].usage if call._calls else {},
                    "cached": call._calls[-1].cached if call._calls else False,
                    "steps": channel.steps,
                    **record,
                }
            )
        return reply


def worker(attempt: Path):
    os.umask(0o077)
    job = load(attempt / "job.json")
    s = Settings(**job["settings"])
    os.environ["HARNESS2_LOCAL_GATEWAY_SOCKET"] = job["gateway_socket"]
    os.environ["MATEH_DOCUMENT_TOOLS"] = "1"
    models, endpoint = preflight(job["gateway_socket"], s)
    for bench, revision in job["manifest_revisions"].items():
        from research_pilots.offline_bench.task_inventory import _installed_revision

        repo = config.jb_repo() if bench == "jb" else config.lab_repo()
        if _installed_revision(repo) != revision:
            raise RuntimeError("BENCHMARK_DEPENDENCY_UNAVAILABLE: installed revision changed")
    real_bun = config.BUN
    config.BUN = install_wrapper(
        attempt / "bin/bun",
        attempt / "traces",
        Path(job["slots"]),
        s.max_model_requests,
        s.session_timeout,
    )
    adapter = LocalBenchmarkAdapter(job["task"]["benchmark"], attempt, s, models)
    if job["task"].get("task_prompt_hash") != digest(adapter.task_prompt(job["task"]["task_id"])):
        raise RuntimeError("BENCHMARK_DEPENDENCY_UNAVAILABLE: task prompt changed")
    source = adapter.task_files(job["task"]["task_id"])
    if job["task"].get("source_files_hash") != digest(files(source) if source else {}):
        raise RuntimeError("BENCHMARK_DEPENDENCY_UNAVAILABLE: task source changed")
    records = []
    prop = ResearchProposer(
        adapter.spec.channels["proposer"],
        audit_dir=attempt / "audit",
        attempts=1,
        settings=s,
        records=records,
    )
    selector = ResearchProposer(
        adapter.spec.channels["selector"],
        audit_dir=attempt / "selector",
        attempts=1,
        settings=s,
        records=records,
    )
    save(
        attempt / "run_start.json",
        {
            "experiment_id": s.experiment_id,
            "run_identity": job["run_identity"],
            "task": job["task"],
            "random_seed": job["seed"],
            "git": local_provenance.git_revision(config.ROOT),
            "model": models.solver.model_id,
            "model_revision": CATALOG["qwen3-coder-30b-a3b-fp8"].revision,
            "quantization": "fp8-block128",
            "endpoint": endpoint,
            "settings": asdict(s),
            "source_hash": digest(
                {p.name: digest(p.read_bytes()) for p in Path(__file__).parent.glob("*.py")}
            ),
        },
    )
    t0 = time.monotonic()
    # Seed identifies an independent stochastic draw/cache namespace; OpenCode's provider does
    # not expose a request seed. Do not pretend this makes GPU sampling deterministic.
    result = run_domain(
        adapter.domain_of(job["task"]["task_id"]),
        [job["task"]["task_id"]],
        s.k,
        adapter=adapter,
        prop=prop,
        runs_root=adapter.spec.runs_root,
        library_root=attempt / "library",
        modes=(mode_token(s.mode),),
        seed=job["seed"],
        selector_prop=selector,
    )
    save(attempt / "calls.json", records)
    save(
        attempt / "worker_result.json",
        {
            "run_identity": job["run_identity"],
            "task": job["task"],
            "random_seed": job["seed"],
            "seed_semantics": "independent repetition identity; provider sampling seed unavailable",
            "experiment_id": s.experiment_id,
            "settings": asdict(s),
            "git": local_provenance.git_revision(config.ROOT),
            "model_name": models.solver.model_id,
            "model_revision": CATALOG["qwen3-coder-30b-a3b-fp8"].revision,
            "quantization": "fp8-block128",
            "endpoint": endpoint,
            "runtime": time.monotonic() - t0,
            "hosted_provider_requests": 0,
            "provider_inference_usd": 0,
            "execution_stratum": "MATEH_LOCAL_SANDBOX_NATIVE_RENDERERS_V1",
            "hidden_evaluation_status": "HIDDEN_EVALUATION_UNAVAILABLE",
            "benchmark_judging": "NOT_RUN",
            "raw_result": result,
            "opencode_revision": subprocess.run(
                ["git", "-C", str(config.OPENCODE_DIR), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
            ).stdout.strip(),
        },
    )
    save(
        attempt / "source_identity.json",
        {
            "research_source_hash": digest(
                {p.name: digest(p.read_bytes()) for p in Path(__file__).parent.glob("*.py")}
            ),
            "core_prompt_hash": digest((config.ROOT / "harness2/core/prompts.py").read_bytes()),
            "sandbox_hash": digest((config.ROOT / "harness2/local/sandbox.py").read_bytes()),
            "opencode_boundary_hash": digest(
                (
                    config.OPENCODE_DIR / "packages/opencode/src/session/mateh-boundary.ts"
                ).read_bytes()
            ),
        },
    )
    config.BUN = real_bun
    from .audit import audit_attempt

    audit_attempt(attempt)
    return 0 if result.get("failed", 1) == 0 else 1


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    p.add_argument(
        "--manifest", type=Path, default=Path("research_pilots/mateh/manifests/natural-v1.json")
    )
    p.add_argument("--output", type=Path, default=Path("research_pilots/mateh/results"))
    p.add_argument("--experiment-id", default="natural-v1")
    p.add_argument("--mode", choices=("parallel", "sequential"), default="parallel")
    p.add_argument("--k", type=int, default=1)
    p.add_argument("--profile", default="local_qwen")
    p.add_argument("--prompt-pack", choices=("native", "adapt", "tts"), default="native")
    p.add_argument("--protocol", choices=("original", "clarified-v1"), default="original")
    for name, default in (
        ("composer-steps", 24),
        ("proposer-steps", 30),
        ("solver-steps", 40),
        ("max-concurrent-tasks", 1),
        ("max-model-requests", 2),
        ("timeout", 14400),
        ("session-timeout", 1800),
    ):
        p.add_argument(f"--{name}", type=int, default=default)
    p.add_argument("--gpu-allowlist", default="")
    p.add_argument("--exclude-gpus", default=os.environ.get("H2Q_EXCLUDE_GPUS", ""))
    p.add_argument("--seeds", help="comma separated subset of preregistered seeds")
    p.add_argument("--benchmark", choices=("jb", "lab"))
    p.add_argument("--limit", type=int, help="maximum task-seed runs (smoke only)")
    p.add_argument("--gateway-socket", default=os.environ.get("HARNESS2_LOCAL_GATEWAY_SOCKET"))
    p.add_argument("--resume", action="store_true")
    p.add_argument("--retry-failed", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    if a.worker:
        return worker(a.worker.resolve())
    s = Settings(**{k: getattr(a, k) for k in Settings.__dataclass_fields__})
    manifest = load(a.manifest)
    verify(manifest)
    seeds = [int(x) for x in a.seeds.split(",")] if a.seeds else manifest["seeds"]
    if len(seeds) != len(set(seeds)) or not set(seeds) <= set(manifest["seeds"]):
        raise ValueError("seeds must be in immutable manifest")
    jobs = [
        {
            "task": t,
            "seed": seed,
            "run_identity": run_identity(s, t["benchmark"], t["task_id"], seed),
        }
        for t in manifest["tasks"]
        if not a.benchmark or t["benchmark"] == a.benchmark
        for seed in seeds
    ]
    if a.limit is not None:
        if a.limit < 1:
            raise ValueError("--limit must be positive")
        jobs = jobs[: a.limit]
    root = a.output.resolve() / s.experiment_id
    configuration = {
        "settings": asdict(s),
        "manifest_hash": manifest["manifest_hash"],
        "model_configuration_fingerprint": resolve_run_model_config(
            profile=s.profile, local_only=True
        ).fingerprint,
        "implementation_hash": digest(
            {
                p.name: digest(p.read_bytes())
                for p in Path(__file__).parent.iterdir()
                if p.is_file() and p.suffix in (".py", ".ts")
            }
        ),
        "jobs": jobs,
        "gateway_socket": str(a.gateway_socket),
    }
    if a.dry_run:
        print(
            json.dumps(
                {"configuration": configuration, "task_seed_count": len(jobs), "model_calls": 0},
                indent=2,
            )
        )
        return 0
    if not root.is_relative_to(config.ROOT / "research_pilots/mateh/results"):
        raise ValueError("private results must be under research_pilots/mateh/results")
    os.umask(0o077)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg_path = root / "configuration.json"
        if cfg_path.exists():
            if not a.resume or load(cfg_path) != configuration:
                raise ValueError("existing experiment: --resume with identical settings required")
        else:
            save(cfg_path, configuration)
        if not a.gateway_socket:
            raise ValueError("start existing local-Qwen launcher and export gateway socket")
        preflight(a.gateway_socket, s)
        boundary = config.OPENCODE_DIR / "packages/opencode/src/session/mateh-boundary.ts"
        if not boundary.is_file():
            raise RuntimeError("install opt-in boundary overlay before collection")
        save(
            root / "process.json",
            {
                "pid": os.getpid(),
                "uid": os.getuid(),
                "boot_id": boot_id(),
                "pid_start": pid_start_ticks(os.getpid()),
            },
            exclusive=False,
        )
        by_id = {j["run_identity"]: j for j in jobs}
        queue = TaskQueue(root / "queue.json", list(by_id), max_retries=0)
        if a.retry_failed:
            for tid, row in queue.state["tasks"].items():
                if row["status"] == "failed":
                    queue._set(tid, status="pending")

        def execute(tid):
            job = by_id[tid]
            run = root / "runs" / tid
            run.mkdir(parents=True, exist_ok=True)
            attempt = run / f"attempt-{queue.state['tasks'][tid]['attempts']:03d}"
            attempt.mkdir(mode=0o700)  # Never overwrite partial attempts.
            save(
                attempt / "job.json",
                {
                    **job,
                    "settings": asdict(s),
                    "manifest_revisions": manifest["installed_revisions"],
                    "slots": str(root / "request_slots"),
                    "gateway_socket": a.gateway_socket,
                },
            )
            with (attempt / "worker.log").open("w") as log:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "research_pilots.mateh.collect",
                        "--worker",
                        str(attempt),
                    ],
                    cwd=config.ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                )
                try:
                    code = proc.wait(timeout=s.timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                    raise TaskFailure("TIMEOUT", str(attempt)) from None
            if code:
                from .audit import audit_attempt

                try:
                    audit_attempt(attempt)
                except (OSError, ValueError, KeyError):
                    pass
                text = (attempt / "worker.log").read_text(errors="replace")
                runtime_details = text + "".join(
                    p.read_text(errors="replace")
                    for p in attempt.glob("executions/*/runtime_errors.json")
                )
                category = (
                    "GPU_OOM"
                    if "out of memory" in runtime_details.lower()
                    else "MODEL_RUNTIME_ERROR"
                )
                if "no candidate produced an artifact" in runtime_details:
                    category = "ARTIFACT_MISSING"
                for candidate in (
                    "BENCHMARK_DEPENDENCY_UNAVAILABLE",
                    "CANDIDATE_GENERATION_FAILED",
                    "CANDIDATE_EXECUTION_FAILED",
                    "ARTIFACT_MISSING",
                ):
                    if candidate in text:
                        category = candidate
                save(attempt / "failure.json", {"category": category, "returncode": code})
                raise TaskFailure(category, str(attempt))
            return {"attempt": str(attempt)}

        stats_before = gateway_get(a.gateway_socket, "/gateway/stats")
        result = queue.run(execute, max_concurrent=s.max_concurrent_tasks)
        stats_after = gateway_get(a.gateway_socket, "/gateway/stats")
        save(
            root / f"gateway_accounting-{queue.state.get('resumes', 0):03d}.json",
            {
                "scope": "gateway totals during this queue invocation; shared-gateway traffic may overlap",
                "before": stats_before,
                "after": stats_after,
                "deltas": {
                    k: stats_after["counts"].get(k, 0) - v
                    for k, v in stats_before["counts"].items()
                },
            },
        )
        print(json.dumps(asdict(result)))
        return 0 if not result.failed and not result.interrupted else 1


if __name__ == "__main__":
    raise SystemExit(main())
