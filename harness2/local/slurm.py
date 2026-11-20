"""Slurm submission helpers.  Node controls and GPU controls are deliberately separate:

* NODE selection uses Slurm's own mechanisms: ``--nodelist``, ``--exclude``, ``--nodes``,
  ``--partition``, ``--constraint``.  Node names are never interpreted as GPU indices.
* GPU COUNT is requested with ``--gpus-per-node`` (GRES); which physical GPUs the job gets is
  Slurm's decision.  Inside the job, ``harness2-gpu`` only ever sees/uses the allocated GPUs
  (allocation-local IDs; see gpu.py).  ``--job-gpu-ids`` filters within that allocation.

No partition names or hostnames are hard-coded; everything comes from the caller.
"""

from __future__ import annotations

import argparse
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

TEMPLATES = {
    "single": "qwen_single_gpu.sbatch",
    "multi_gpu": "qwen_multi_gpu.sbatch",
    "multinode": "qwen_a100_multinode.sbatch",
    "gh200": "qwen_gh200.sbatch",
    "harness2": "harness2_job.sbatch",
}
_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_TIME = re.compile(r"^(\d+-)?\d{1,2}(:\d{2}){0,2}$")


def expand_nodelist(spec: str) -> list[str]:
    """Expand ``gpu[01-03,07],gh-1`` (subset of Slurm hostlist syntax). Prefer ``scontrol``."""
    if not spec:
        return []
    if shutil.which("scontrol"):
        try:
            out = subprocess.run(["scontrol", "show", "hostnames", spec], capture_output=True,
                                 text=True, timeout=20, check=True).stdout.split()
            if out:
                return out
        except (subprocess.SubprocessError, OSError):
            pass
    hosts, depth, cur = [], 0, ""
    for ch in spec + ",":
        if ch == "," and depth == 0:
            if cur:
                hosts.append(cur)
            cur = ""
            continue
        depth += ch == "["
        depth -= ch == "]"
        cur += ch
    out: list[str] = []
    for h in hosts:
        m = re.match(r"^(.*)\[([^\]]+)\](.*)$", h)
        if not m:
            out.append(h)
            continue
        pre, body, post = m.groups()
        for part in body.split(","):
            if "-" in part:
                a, b = part.split("-", 1)
                width = len(a)
                out += [f"{pre}{i:0{width}d}{post}" for i in range(int(a), int(b) + 1)]
            else:
                out.append(f"{pre}{part}{post}")
    return out


def _check_hosts(value: str, flag: str) -> None:
    for h in expand_nodelist(value) if "[" in value else value.split(","):
        h = h.strip()
        if not h:
            continue
        if h.isdigit():
            raise ValueError(f"{flag} expects node NAMES, got {h!r} (GPU indices go to --job-gpu-ids)")
        if not _HOST.match(h):
            raise ValueError(f"{flag}: invalid node name {h!r}")


def build_sbatch_args(a) -> list[str]:
    args = ["sbatch", "--parsable", f"--job-name={a.job_name}"]
    if a.partition:
        args.append(f"--partition={a.partition}")
    if a.account:
        args.append(f"--account={a.account}")
    if a.qos:
        args.append(f"--qos={a.qos}")
    if a.constraint:
        args.append(f"--constraint={a.constraint}")
    if a.nodelist:
        _check_hosts(a.nodelist, "--nodelist")
        args.append(f"--nodelist={a.nodelist}")
    if a.exclude:
        _check_hosts(a.exclude, "--exclude")
        args.append(f"--exclude={a.exclude}")
    if a.nodes < 1:
        raise ValueError("--nodes must be >= 1")
    args.append(f"--nodes={a.nodes}")
    if a.nodelist and len(expand_nodelist(a.nodelist)) > a.nodes:
        raise ValueError("--nodelist names more nodes than --nodes requests")
    args.append("--ntasks-per-node=1")
    if a.gpus_per_node < 1:
        raise ValueError("--gpus-per-node must be >= 1 for a model server job")
    gres = f"{a.gpu_type}:{a.gpus_per_node}" if a.gpu_type else str(a.gpus_per_node)
    args.append(f"--gpus-per-node={gres}")
    if a.cpus_per_task:
        args.append(f"--cpus-per-task={a.cpus_per_task}")
    if a.mem:
        if not re.fullmatch(r"\d+[KMGT]?", a.mem):
            raise ValueError("--mem must look like 128G")
        args.append(f"--mem={a.mem}")
    if not _TIME.match(a.time):
        raise ValueError("--time must be [D-]HH[:MM[:SS]]")
    args.append(f"--time={a.time}")
    # SIGTERM to the batch shell 5 minutes before the limit -> checkpoint + clean shutdown.
    args.append(f"--signal=B:TERM@{a.signal_lead_seconds}")
    out_dir = Path(a.log_dir).expanduser()
    args += [f"--output={out_dir}/%x-%j.out", f"--error={out_dir}/%x-%j.err"]
    exports = ["ALL"]
    for k in ("H2Q_MODEL", "H2Q_MODEL_DIR", "H2Q_VENV", "H2Q_JOB_GPU_IDS", "H2Q_MAX_MODEL_LEN",
              "H2Q_MAX_NUM_SEQS", "H2Q_REPLICAS_PER_NODE", "H2Q_MULTINODE_MODE", "H2Q_RUN"):
        v = getattr(a, k.lower().removeprefix("h2q_"), None)
        if v in (None, ""):
            continue
        v = str(v)
        if k == "H2Q_JOB_GPU_IDS":
            v = v.replace(",", ":")  # --export is comma separated; the job script maps ':' -> ','
        if "," in v or "=" in v:
            raise ValueError(f"{k} value {v!r} cannot contain ',' or '=' (Slurm --export syntax)")
        exports.append(f"{k}={v}")
    args.append("--export=" + ",".join(exports))
    return args


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="submit_job.sh", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--template", choices=sorted(TEMPLATES), default="single")
    p.add_argument("--job-name", default="harness2-qwen")
    p.add_argument("--partition")
    p.add_argument("--account")
    p.add_argument("--qos")
    p.add_argument("--constraint", help="node feature, e.g. a100|gh200 (site specific)")
    p.add_argument("--nodelist", help="node NAMES to use (Slurm --nodelist)")
    p.add_argument("--exclude", help="node NAMES to avoid (Slurm --exclude)")
    p.add_argument("--nodes", type=int, default=1)
    p.add_argument("--gpus-per-node", type=int, default=1)
    p.add_argument("--gpu-type", help="GRES type, e.g. a100 (site specific)")
    p.add_argument("--cpus-per-task", type=int, default=16)
    p.add_argument("--mem", default="128G")
    p.add_argument("--time", default="04:00:00")
    p.add_argument("--signal-lead-seconds", type=int, default=300)
    p.add_argument("--log-dir", default="slurm-logs")
    p.add_argument("--model", help="catalog key (H2Q_MODEL)")
    p.add_argument("--model-dir", help="shared weights directory (H2Q_MODEL_DIR)")
    p.add_argument("--venv", help="serving venv (H2Q_VENV)")
    p.add_argument("--job-gpu-ids", help="allocation-LOCAL GPU ids to use inside the job")
    p.add_argument("--max-model-len", type=int)
    p.add_argument("--max-num-seqs", type=int)
    p.add_argument("--replicas-per-node", type=int)
    p.add_argument("--multinode-mode", choices=("replicas", "pipeline"))
    p.add_argument("--run", help="command to run against the endpoint (H2Q_RUN), e.g. smoke|cite|pave")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    if a.template == "multinode" and a.nodes < 2:
        p.error("the multinode template needs --nodes >= 2")
    if a.template in ("single", "gh200") and a.nodes != 1:
        p.error(f"the {a.template} template is single-node")
    script = Path(__file__).resolve().parents[2] / "scripts" / "slurm" / TEMPLATES[a.template]
    try:
        cmd = build_sbatch_args(a) + [str(script)]
    except ValueError as exc:
        p.error(str(exc))
    print("+ " + " ".join(shlex.quote(c) for c in cmd))
    if a.dry_run:
        return 0
    if not shutil.which("sbatch"):
        print("ERROR: sbatch not found: this host is not a Slurm submit node", file=sys.stderr)
        return 2
    Path(a.log_dir).expanduser().mkdir(parents=True, exist_ok=True)
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
