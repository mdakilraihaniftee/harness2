"""Bounded throughput/latency benchmark for a local endpoint (direct server or gateway).

Requests are agent-shaped: a long, partly shared prefix (system prompt + tool schemas, like an
OpenCode session) plus a unique task suffix, streamed, with a fixed output budget.  For each
concurrency level it reports TTFT, per-request decode tokens/s, aggregate output tokens/s,
requests/min, errors, and NVML GPU memory/utilization sampled during the level.
"""

from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .smoke import TOOLS

SHARED_PREFIX = ("You are an autonomous coding agent operating inside a repository. Follow the "
                 "harness rules exactly, use tools when useful, and report concisely. ") * 60


def stream_request(base: str, key: str | None, uds: str | None, model: str, max_tokens: int, idx: int) -> dict:
    """True streaming read so TTFT is measured client-side."""
    import http.client
    import socket
    from urllib.parse import urlsplit

    body = json.dumps({
        "model": model, "stream": True, "max_tokens": max_tokens, "temperature": 0.7,
        "stream_options": {"include_usage": True}, "tools": TOOLS, "ignore_eos": True,
        "messages": [
            {"role": "system", "content": SHARED_PREFIX},
            {"role": "user", "content": f"Task {idx} ({uuid.uuid4().hex}): write a detailed plan "
                                        "for refactoring a CSV ledger parser, step by step."}]}).encode()
    u = urlsplit(base)
    if uds:
        class C(http.client.HTTPConnection):
            def connect(self):
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.settimeout(900)
                self.sock.connect(uds)
        conn = C("localhost", timeout=900)
    else:
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=900)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    t0 = time.monotonic()
    conn.request("POST", u.path.rstrip("/") + "/chat/completions", body=body, headers=headers)
    r = conn.getresponse()
    ttft, usage, buf = None, {}, b""
    while True:
        chunk = r.read1(65536)
        if not chunk:
            break
        if ttft is None and b'"content"' in chunk or (ttft is None and b'"tool_calls"' in chunk):
            ttft = time.monotonic() - t0
        buf = (buf + chunk)[-8192:]
    end = time.monotonic()
    for line in buf.decode(errors="replace").splitlines():
        if line.startswith("data: {") and '"usage"' in line:
            try:
                usage = json.loads(line[6:]).get("usage") or usage
            except ValueError:
                pass
    conn.close()
    ct = usage.get("completion_tokens") or 0
    return {"status": r.status, "latency_s": end - t0, "ttft_s": ttft,
            "decode_tps": (ct / (end - t0 - ttft)) if (ttft and end - t0 - ttft > 0 and ct) else None,
            "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": ct}


class GpuSampler(threading.Thread):
    def __init__(self, uuids: list[str], interval: float = 0.5):
        super().__init__(daemon=True)
        self.uuids, self.interval, self.samples, self.stop_ev = set(uuids), interval, [], threading.Event()

    def run(self):
        try:
            import pynvml as N

            N.nvmlInit()
            hs = [N.nvmlDeviceGetHandleByIndex(i) for i in range(N.nvmlDeviceGetCount())]
            hs = [(N.nvmlDeviceGetUUID(h), h) for h in hs]
            while not self.stop_ev.is_set():
                for u, h in hs:
                    u = u.decode() if isinstance(u, bytes) else u
                    if self.uuids and u not in self.uuids:
                        continue
                    m = N.nvmlDeviceGetMemoryInfo(h)
                    ut = N.nvmlDeviceGetUtilizationRates(h)
                    self.samples.append({"uuid": u, "used_gib": m.used / 1024**3, "util": ut.gpu})
                time.sleep(self.interval)
            N.nvmlShutdown()
        except Exception as exc:  # sampling is best effort
            self.samples.append({"error": str(exc)})

    def summary(self) -> dict:
        out = {}
        for u in {s.get("uuid") for s in self.samples if s.get("uuid")}:
            rows = [s for s in self.samples if s.get("uuid") == u]
            out[u] = {"max_used_gib": round(max(r["used_gib"] for r in rows), 2),
                      "mean_util": round(statistics.mean(r["util"] for r in rows), 1),
                      "max_util": max(r["util"] for r in rows)}
        return out


def run_level(base, key, uds, model, conc, n, max_tokens, uuids):
    sampler = GpuSampler(uuids)
    sampler.start()
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=conc) as ex:
        rows = list(ex.map(lambda i: _safe(stream_request, base, key, uds, model, max_tokens, i), range(n)))
    wall = time.monotonic() - t0
    sampler.stop_ev.set()
    sampler.join(timeout=5)
    ok = [r for r in rows if r.get("status") == 200]
    toks = sum(r.get("completion_tokens") or 0 for r in ok)

    def pct(vals, p):
        vals = sorted(v for v in vals if v is not None)
        return round(vals[min(len(vals) - 1, int(p * len(vals)))], 3) if vals else None

    return {
        "concurrency": conc, "requests": n, "ok": len(ok), "errors": n - len(ok), "wall_s": round(wall, 2),
        "aggregate_output_tps": round(toks / wall, 1), "requests_per_min": round(60 * len(ok) / wall, 1),
        "ttft_p50_s": pct([r["ttft_s"] for r in ok], 0.5), "ttft_p95_s": pct([r["ttft_s"] for r in ok], 0.95),
        "latency_p50_s": pct([r["latency_s"] for r in ok], 0.5),
        "decode_tps_per_request_p50": pct([r.get("decode_tps") for r in ok], 0.5),
        "prompt_tokens_mean": round(statistics.mean([r["prompt_tokens"] or 0 for r in ok]), 0) if ok else None,
        "gpu": sampler.summary(),
        "error_samples": [r.get("error") for r in rows if r.get("status") != 200][:3],
    }


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as exc:  # count, never crash the sweep
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="harness2-qwen bench", description=__doc__)
    ap.add_argument("--server", help="Harness² server name (direct)")
    ap.add_argument("--unix-socket", help="gateway socket")
    ap.add_argument("--model")
    ap.add_argument("--uuids", default="", help="GPU UUIDs to sample (default: from --server)")
    ap.add_argument("--concurrency", default="1,4,8")
    ap.add_argument("--requests-per-level", type=int, default=0, help="default: 2 x concurrency (min 4)")
    ap.add_argument("--max-tokens", type=int, default=256)
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    key, base, uuids = None, "http://localhost/v1", [u for u in a.uuids.split(",") if u]
    if a.server:
        from .server import load_state

        st = load_state(a.server)
        base, key, model = st.base_url, st.api_key, st.served_name
        uuids = uuids or st.uuids
    else:
        model = a.model
    if not model:
        ap.error("--model or --server required")
    _safe(stream_request, base, key, a.unix_socket, model, 16, -1)  # warm-up (prefix cache, graphs)
    levels = []
    for c in [int(x) for x in a.concurrency.split(",")]:
        n = a.requests_per_level or max(4, 2 * c)
        lv = run_level(base, key, a.unix_socket, model, c, n, a.max_tokens, uuids)
        levels.append(lv)
        print(f"[{a.label}] c={c:<3d} ok={lv['ok']}/{n} agg={lv['aggregate_output_tps']:7.1f} tok/s "
              f"ttft_p50={lv['ttft_p50_s']}s decode/req={lv['decode_tps_per_request_p50']} tok/s "
              f"req/min={lv['requests_per_min']} gpu={lv['gpu']}", flush=True)
    rec = {"label": a.label, "model": model, "max_tokens": a.max_tokens, "levels": levels,
           "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
