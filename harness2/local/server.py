"""vLLM server lifecycle: command construction, launch, health wait, owned-only shutdown.

A server is described by a 0600 state file in ``$H2Q_STATE_DIR/servers/<name>.json``.  Stop
only ever signals a process group whose state file was written by this user on this host and
boot, whose leader PID still has the recorded start time, and whose command line is ``vllm``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import catalog
from .locks import LockDir, boot_id, make_reservation, pid_start_ticks

SECRET_ENV_PREFIXES = ("OPENAI_", "OPENROUTER_", "ANTHROPIC_", "GOOGLE_API", "GEMINI_", "HARNESS2_CODEX_",
                       "HARNESS2_JUDGE_", "HARNESS2_CUSTOM_", "SERPER_", "YDC_", "JUDGE_", "VERTEX_")

OOM_PATTERNS = re.compile(
    r"CUDA out of memory|OutOfMemoryError|torch\.OutOfMemoryError|"
    r"Free memory on device .* is less than desired GPU memory utilization|"
    r"No available memory for the cache blocks|insufficient KV cache",
    re.I,
)


def state_root() -> Path:
    root = Path(os.environ.get("H2Q_STATE_DIR") or f"/scratch/{os.environ.get('USER', 'user')}/harness2-qwen/state")
    return root


@dataclass
class ServerState:
    name: str
    model_key: str
    repo: str
    revision: str
    served_name: str
    model_path: str
    host: str
    port: int
    base_url: str
    api_key: str
    pid: int
    pgid: int
    pid_start: int | None
    boot_id: str
    hostname: str
    uid: int
    uuids: list[str]
    gpu_indices: list[int]
    cuda_visible_devices: str
    tp: int
    pp: int
    max_model_len: int
    max_num_seqs: int
    gpu_memory_utilization: float
    kv_cache_dtype: str
    log_path: str
    command: list[str]
    started_at: float
    vllm_version: str = ""
    slurm_job_id: str | None = None
    status: str = "starting"
    memory_estimate: dict = field(default_factory=dict)

    def public(self) -> dict:
        d = asdict(self)
        d["api_key"] = "<local-token: in 0600 state file>"
        return d


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def find_free_port(host: str, start: int, span: int = 50) -> int:
    for p in range(start, start + span):
        if port_free(host, p) and not any(s.port == p for s in list_states()):
            return p
    raise RuntimeError(f"no free port in {start}..{start + span - 1} on {host}")


def check_bind_host(host: str, allow_private: bool) -> None:
    if host in ("127.0.0.1", "localhost", "::1"):
        return
    if host in ("0.0.0.0", "::", ""):
        raise ValueError("refusing to bind the model API on all interfaces; use 127.0.0.1 "
                         "or an explicit private cluster address with --allow-private-bind")
    if not allow_private:
        raise ValueError(f"binding to {host} requires --allow-private-bind (cluster-internal only)")
    import ipaddress

    try:
        ip = ipaddress.ip_address(socket.gethostbyname(host))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot resolve bind host {host}: {exc}") from exc
    if not (ip.is_private or ip.is_loopback):
        raise ValueError(f"{host} resolves to public address {ip}; refusing")


def clean_server_env(base: dict[str, str]) -> dict[str, str]:
    env = {k: v for k, v in base.items() if not k.startswith(SECRET_ENV_PREFIXES)}
    for k in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "AWS_ACCESS_KEY_ID"):
        env.pop(k, None)
    env.update(
        {
            "HF_HUB_OFFLINE": "1",  # weights are local & verified; no hub traffic at serve time
            "TRANSFORMERS_OFFLINE": "1",
            "VLLM_NO_USAGE_STATS": "1",
            "DO_NOT_TRACK": "1",
            "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
        }
    )
    return env


def build_command(
    *,
    venv: Path,
    entry: catalog.ModelEntry,
    model_path: Path,
    host: str,
    port: int,
    api_key: str,
    tp: int,
    pp: int,
    max_model_len: int,
    max_num_seqs: int,
    gpu_memory_utilization: float,
    kv_cache_dtype: str = "auto",
    prefix_caching: bool = True,
    enforce_eager: bool = False,
    distributed_backend: str | None = None,
    extra: list[str] | None = None,
) -> list[str]:
    cmd = [
        str(venv / "bin" / "vllm"), "serve", str(model_path),
        "--served-model-name", entry.served_name,
        "--host", host, "--port", str(port),
        "--api-key", api_key,
        "--tensor-parallel-size", str(tp),
        "--pipeline-parallel-size", str(pp),
        "--max-model-len", str(max_model_len),
        "--max-num-seqs", str(max_num_seqs),
        "--gpu-memory-utilization", f"{gpu_memory_utilization:.2f}",
        "--kv-cache-dtype", kv_cache_dtype,
        "--enable-auto-tool-choice", "--tool-call-parser", entry.tool_parser,
        "--seed", "0",
        "--disable-uvicorn-access-log",
    ]
    if entry.reasoning_parser:
        cmd += ["--reasoning-parser", entry.reasoning_parser]
    cmd += ["--enable-prefix-caching"] if prefix_caching else ["--no-enable-prefix-caching"]
    if enforce_eager:
        cmd.append("--enforce-eager")
    if distributed_backend:
        cmd += ["--distributed-executor-backend", distributed_backend]
    cmd += list(entry.extra_vllm_args)
    cmd += list(extra or [])
    return cmd


def redact_cmd(cmd: list[str]) -> list[str]:
    out = list(cmd)
    for i, tok in enumerate(out[:-1]):
        if tok == "--api-key":
            out[i + 1] = "<redacted>"
    return out


def _state_path(name: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise ValueError(f"invalid server name {name!r}")
    return state_root() / "servers" / f"{name}.json"


def write_state(st: ServerState) -> Path:
    p = _state_path(st.name)
    p.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(p.parent, 0o700)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(asdict(st), fh, indent=2)
    os.replace(tmp, p)
    return p


def load_state(name: str) -> ServerState:
    return ServerState(**json.loads(_state_path(name).read_text()))


def list_states() -> list[ServerState]:
    d = state_root() / "servers"
    out = []
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            out.append(ServerState(**json.loads(p.read_text())))
        except (OSError, ValueError, TypeError):
            continue
    return out


def owned_and_alive(st: ServerState) -> tuple[bool, str]:
    if st.uid != os.getuid():
        return False, "state file belongs to another uid"
    if st.hostname != socket.gethostname():
        return False, f"server runs on {st.hostname}, not this host"
    if st.boot_id != boot_id():
        return False, "host rebooted since launch"
    start = pid_start_ticks(st.pid)
    if start is None:
        return False, "process is gone"
    try:
        if Path(f"/proc/{st.pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
            return False, "process exited (zombie)"
    except (OSError, IndexError):
        return False, "process is gone"
    if st.pid_start is not None and start != st.pid_start:
        return False, "PID was reused by another process"
    try:
        cmdline = Path(f"/proc/{st.pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return False, "cannot read process command line"
    if "vllm" not in cmdline:
        return False, "process is not a vLLM server"
    try:
        if os.getpgid(st.pid) != st.pgid:
            return False, "process group changed"
    except OSError:
        return False, "process is gone"
    return True, "alive"


def http_json(url: str, *, api_key: str | None = None, timeout: float = 5.0, body: dict | None = None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None)
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return r.status, (json.loads(raw) if raw.strip() else None)


def health(st: ServerState, timeout: float = 5.0) -> dict:
    root = st.base_url.rsplit("/v1", 1)[0]
    out = {"healthy": False, "models": [], "error": ""}
    try:
        code, _ = http_json(f"{root}/health", timeout=timeout)
        out["health_status"] = code
        code, payload = http_json(f"{st.base_url}/models", api_key=st.api_key, timeout=timeout)
        out["models"] = [m.get("id") for m in (payload or {}).get("data", [])]
        out["healthy"] = code == 200 and st.served_name in out["models"]
        if code == 200 and st.served_name not in out["models"]:
            out["error"] = f"served model mismatch: {out['models']}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def classify_log(log_path: str) -> str:
    try:
        tail = Path(log_path).read_text(errors="replace")[-20000:]
    except OSError:
        return "UNKNOWN"
    if OOM_PATTERNS.search(tail):
        return "GPU_MEMORY"
    if re.search(r"Address already in use|error while attempting to bind", tail):
        return "PORT_CONFLICT"
    if re.search(r"No such file or directory: '(ninja|nvcc|gcc|g\+\+|cc)'", tail):
        return "JIT_TOOLCHAIN"
    if re.search(r"config\.json.*No such file|does not appear to have a file named|not a valid model", tail):
        return "MODEL_FILES"
    if re.search(r"CUDA error|NCCL error|cudaError", tail):
        return "CUDA_RUNTIME"
    return "STARTUP_FAILURE"


def launch(
    *,
    name: str,
    entry: catalog.ModelEntry,
    model_path: Path,
    venv: Path,
    placement,
    cuda_visible: str,
    host: str,
    port: int,
    max_model_len: int,
    max_num_seqs: int,
    kv_cache_dtype: str,
    prefix_caching: bool,
    enforce_eager: bool,
    log_dir: Path,
    lock_dir: LockDir,
    exclusive: bool,
    memory_estimate: dict,
    extra: list[str] | None = None,
    dry_run: bool = False,
    distributed_backend: str | None = None,
) -> tuple[ServerState, list[str]]:
    if not (model_path / "config.json").is_file():
        raise FileNotFoundError(f"model weights not found at {model_path} (run download_model.sh)")
    verified = model_path / ".harness2_verified.json"
    if verified.is_file():
        meta = json.loads(verified.read_text())
        if meta.get("revision") != entry.revision:
            raise RuntimeError(f"weights at {model_path} are revision {meta.get('revision')}, "
                               f"catalog pins {entry.revision}")
    p = _state_path(name)
    if p.is_file():
        prior = load_state(name)
        alive, why = owned_and_alive(prior)
        if alive:
            raise RuntimeError(f"server {name!r} is already running (pid {prior.pid}); stop it first")
    if not port_free(host, port):
        raise RuntimeError(f"port {port} on {host} is in use (PORT_CONFLICT); pick --port")
    api_key = secrets.token_urlsafe(24)
    cmd = build_command(
        venv=venv, entry=entry, model_path=model_path, host=host, port=port, api_key=api_key,
        tp=placement.tp, pp=placement.pp, max_model_len=max_model_len, max_num_seqs=max_num_seqs,
        gpu_memory_utilization=placement.gpu_memory_utilization, kv_cache_dtype=kv_cache_dtype,
        prefix_caching=prefix_caching, enforce_eager=enforce_eager, extra=extra,
        distributed_backend=distributed_backend,
    )
    if dry_run:
        return None, redact_cmd(cmd)  # type: ignore[return-value]
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{name}-{time.strftime('%Y%m%dT%H%M%S')}.log"
    env = clean_server_env(dict(os.environ))
    env["CUDA_VISIBLE_DEVICES"] = cuda_visible
    # vLLM/FlashInfer JIT-build kernels with tools (ninja) installed in the serving venv.
    env["PATH"] = f"{venv / 'bin'}:{env.get('PATH', '/usr/bin:/bin')}"
    env["VIRTUAL_ENV"] = str(venv)
    with lock_dir.mutex():
        # Re-check reservations under the mutex right before launching (no TOCTOU between two
        # Harness² launchers); the caller computed the plan from a fresh snapshot.
        logf = open(log_path, "ab", buffering=0)
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True, close_fds=True)
        for uuid in placement.uuids:
            lock_dir.write(make_reservation(uuid, pid=proc.pid, reserved_gib=placement.need_gib_per_gpu,
                                            exclusive=exclusive, purpose=f"vllm:{entry.served_name}:{name}"))
    vllm_version = ""
    with contextlib.suppress(Exception):
        vllm_version = subprocess.run([str(venv / "bin" / "python"), "-c",
                                       "import vllm;print(vllm.__version__)"],
                                      capture_output=True, text=True, timeout=60).stdout.strip()
    st = ServerState(
        name=name, model_key=entry.key, repo=entry.repo, revision=entry.revision,
        served_name=entry.served_name, model_path=str(model_path), host=host, port=port,
        base_url=f"http://{host}:{port}/v1", api_key=api_key, pid=proc.pid, pgid=os.getpgid(proc.pid),
        pid_start=pid_start_ticks(proc.pid), boot_id=boot_id(), hostname=socket.gethostname(),
        uid=os.getuid(), uuids=placement.uuids, gpu_indices=[g.index for g in placement.gpus],
        cuda_visible_devices=cuda_visible, tp=placement.tp, pp=placement.pp,
        max_model_len=max_model_len, max_num_seqs=max_num_seqs,
        gpu_memory_utilization=placement.gpu_memory_utilization, kv_cache_dtype=kv_cache_dtype,
        log_path=str(log_path), command=redact_cmd(cmd), started_at=time.time(),
        vllm_version=vllm_version, slurm_job_id=os.environ.get("SLURM_JOB_ID"),
        memory_estimate=memory_estimate,
    )
    write_state(st)
    return st, redact_cmd(cmd)


def wait_ready(st: ServerState, *, timeout: float, poll: float = 5.0, lock_dir: LockDir | None = None,
               progress=None) -> dict:
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        alive, why = owned_and_alive(st)
        if not alive:
            st.status = "failed:" + classify_log(st.log_path)
            write_state(st)
            if lock_dir:
                lock_dir.release(pid=st.pid)
            raise RuntimeError(f"server {st.name} exited during startup ({why}); category "
                               f"{st.status.split(':', 1)[1]}; see {st.log_path}")
        last = health(st)
        if last["healthy"]:
            st.status = "running"
            write_state(st)
            if lock_dir:
                lock_dir.mark_running(st.pid)
            return last
        if progress:
            progress(last)
        time.sleep(poll)
    st.status = "failed:LOAD_TIMEOUT"
    write_state(st)
    stop(st.name, lock_dir=lock_dir)
    raise TimeoutError(f"server {st.name} not healthy after {timeout:.0f}s (last: {last}); stopped it")


def group_members(pgid: int, *, min_start: int | None = None) -> list[int]:
    """PIDs owned by this uid whose process group is ``pgid`` (and not older than the leader)."""
    out = []
    uid = os.getuid()
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            if d.stat().st_uid != uid or os.getpgid(int(d.name)) != pgid:
                continue
        except OSError:
            continue
        start = pid_start_ticks(int(d.name))
        if min_start is not None and (start is None or start < min_start):
            continue
        out.append(int(d.name))
    return out


def stop(name: str, *, lock_dir: LockDir | None = None, grace: float = 60.0) -> str:
    st = load_state(name)
    alive, why = owned_and_alive(st)
    if not alive:
        if lock_dir and st.uid == os.getuid():
            lock_dir.release(pid=st.pid)
        if st.uid == os.getuid() and st.hostname == socket.gethostname():
            st.status = f"stopped ({why})"
            write_state(st)
        return f"{name}: not running ({why}); nothing signalled"
    os.killpg(st.pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if pid_start_ticks(st.pid) is None:
            break
        time.sleep(1)
    else:
        # Still ours (re-verified) -> SIGKILL only our own process group.
        if owned_and_alive(st)[0]:
            os.killpg(st.pgid, signal.SIGKILL)
    # Reap stragglers of OUR group only (vLLM engine/worker children share the pgid). Each one is
    # re-checked individually: same uid, same pgid, and started after the server leader.
    time.sleep(2)
    for pid in group_members(st.pgid, min_start=st.pid_start):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)
    if lock_dir:
        lock_dir.release(pid=st.pid)
    st.status = "stopped"
    write_state(st)
    return f"{name}: stopped pid {st.pid} (pgid {st.pgid}); GPUs {st.uuids} released"


__all__ = [
    "ServerState", "build_command", "check_bind_host", "classify_log", "clean_server_env",
    "find_free_port", "health", "launch", "list_states", "load_state", "owned_and_alive",
    "port_free", "stop", "wait_ready",
]
