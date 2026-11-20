"""Reproducibility record for every local-model experiment (Phase N requirements)."""

from __future__ import annotations

import socket
import subprocess
import time
from pathlib import Path

from . import gpu as G
from . import server as S


def git_revision(root: Path) -> dict:
    def run(*a):
        try:
            return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True,
                                  timeout=20).stdout.strip()
        except OSError:
            return ""

    return {"commit": run("rev-parse", "HEAD"), "dirty": bool(run("status", "--porcelain"))}


def serving_record(server_names: list[str] | None = None) -> dict:
    states = [S.load_state(n) for n in server_names] if server_names else [
        s for s in S.list_states() if s.status == "running"]
    gpus = {}
    try:
        gpus = {g.uuid: g for g in G.discover()[0]}
    except Exception:  # provenance must not fail the experiment
        pass
    replicas = []
    for st in states:
        replicas.append({
            "server": st.name, "model_key": st.model_key, "repo": st.repo, "revision": st.revision,
            "served_name": st.served_name, "vllm_version": st.vllm_version, "host": st.hostname,
            "slurm_job_id": st.slurm_job_id, "tensor_parallel_size": st.tp,
            "pipeline_parallel_size": st.pp, "max_model_len": st.max_model_len,
            "max_num_seqs": st.max_num_seqs, "kv_cache_dtype": st.kv_cache_dtype,
            "gpu_memory_utilization": st.gpu_memory_utilization,
            "gpus": [{"uuid": u, "index": i, "name": gpus[u].name if u in gpus else None,
                      "used_mib_now": gpus[u].used_mib if u in gpus else None}
                     for u, i in zip(st.uuids, st.gpu_indices)],
            "command": st.command,
        })
    return {"node": socket.gethostname(), "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "replicas": replicas}


__all__ = ["git_revision", "serving_record"]
