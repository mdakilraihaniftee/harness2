"""Local-only inference gateway: the single egress point for sandboxed agents.

* Upstreams are only Harness²-launched local vLLM servers (state files), all serving the SAME
  model/revision.  There is no other upstream and no fallback of any kind.
* Every request must name the served model; anything else is rejected (403).
* Backpressure: ``--max-concurrent-requests`` and ``--max-inflight-tokens`` bound the load; a
  request waits up to ``--queue-timeout`` and then gets 503 (agents retry/fail, never reroute).
* Least-inflight routing across healthy replicas; a replica that fails health is drained.
* One JSONL event per request (latency, TTFT, usage, replica) for accounting/provenance.

Listens on a Unix socket (mounted into the bubblewrap sandbox) and/or a loopback TCP port.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import signal
import socketserver
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import server as S

ALLOWED = {("GET", "/v1/models"), ("GET", "/health"), ("POST", "/v1/chat/completions"),
           ("POST", "/v1/completions"), ("GET", "/gateway/stats")}


class Upstream:
    def __init__(self, st: S.ServerState):
        self.st = st
        u = urlsplit(st.base_url)
        self.host, self.port = u.hostname, u.port
        self.inflight = 0
        self.healthy = False
        self.requests = 0
        self.failures = 0


class Gateway:
    def __init__(self, states: list[S.ServerState], *, max_requests: int, max_inflight_tokens: int,
                 queue_timeout: float, events: Path, request_cap: int | None = None):
        if not states:
            raise RuntimeError("no running Harness² local servers to route to")
        names = {(s.served_name, s.revision) for s in states}
        if len(names) != 1:
            raise RuntimeError(f"replicas serve different models/revisions {names}; refusing to mix")
        self.served_name, self.revision = names.pop()
        self.upstreams = [Upstream(s) for s in states]
        self.sem = threading.BoundedSemaphore(max_requests)
        self.max_requests = max_requests
        self.max_inflight_tokens = max_inflight_tokens
        self.inflight_tokens = 0
        self.cond = threading.Condition()
        self.queue_timeout = queue_timeout
        self.events = events
        self.events.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.request_cap = request_cap
        self.counts = {"requests": 0, "ok": 0, "rejected": 0, "errors": 0, "prompt_tokens": 0,
                       "completion_tokens": 0, "queued_503": 0}
        self.stop = threading.Event()

    # -- health -------------------------------------------------------------------------
    def refresh(self) -> None:
        for u in self.upstreams:
            alive, _ = S.owned_and_alive(u.st) if u.st.hostname == os.uname().nodename else (True, "")
            u.healthy = bool(alive and S.health(u.st, timeout=5)["healthy"])

    def health_loop(self, every: float = 10.0) -> None:
        while not self.stop.wait(every):
            self.refresh()

    def pick(self) -> Upstream | None:
        with self.lock:
            ok = [u for u in self.upstreams if u.healthy]
            if not ok:
                return None
            u = min(ok, key=lambda x: (x.inflight, x.requests))
            u.inflight += 1
            u.requests += 1
            return u

    def release(self, u: Upstream) -> None:
        with self.lock:
            u.inflight -= 1

    # -- token budget --------------------------------------------------------------------
    def acquire_tokens(self, n: int, deadline: float) -> bool:
        n = min(n, self.max_inflight_tokens)
        with self.cond:
            while self.inflight_tokens + n > self.max_inflight_tokens:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self.cond.wait(left)
            self.inflight_tokens += n
            return True

    def release_tokens(self, n: int) -> None:
        with self.cond:
            self.inflight_tokens -= min(n, self.max_inflight_tokens)
            self.cond.notify_all()

    def log(self, rec: dict) -> None:
        line = json.dumps(rec, sort_keys=True) + "\n"
        with self.lock:
            fd = os.open(self.events, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a") as fh:
                fh.write(line)

    def stats(self) -> dict:
        return {
            "served_model": self.served_name,
            "max_concurrent_requests": self.max_requests,
            "revision": self.revision,
            "counts": dict(self.counts),
            "inflight_tokens": self.inflight_tokens,
            "upstreams": [
                {"name": u.st.name, "healthy": u.healthy, "inflight": u.inflight,
                 "requests": u.requests, "failures": u.failures, "uuids": u.st.uuids}
                for u in self.upstreams
            ],
        }


def estimate_tokens(body: dict) -> int:
    chars = len(json.dumps(body.get("messages") or body.get("prompt") or "", ensure_ascii=False))
    chars += len(json.dumps(body.get("tools") or [], ensure_ascii=False))
    return chars // 3 + int(body.get("max_tokens") or body.get("max_completion_tokens") or 1024)


def make_handler(gw: Gateway):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "harness2-local-gateway"

        def log_message(self, *a):  # UDS peers have no address; keep stderr clean
            pass

        def _send(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def _reject(self, code: int, msg: str, rid: str) -> None:
            gw.counts["rejected"] += 1
            gw.log({"ts": time.time(), "id": rid, "status": code, "rejected": msg, "path": self.path})
            self._send(code, {"error": {"message": f"LOCAL_ONLY_BLOCK: {msg}", "type": "harness2_local_only", "code": code}})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._reject(405, "method not allowed", uuid.uuid4().hex[:12])

        do_DELETE = do_PATCH = do_PUT

        def _handle(self, method: str) -> None:
            rid = uuid.uuid4().hex[:12]
            path = urlsplit(self.path).path.rstrip("/")
            if (method, path) not in ALLOWED:
                return self._reject(404, f"{method} {path} is not an allowed local endpoint", rid)
            if path == "/health":
                ok = any(u.healthy for u in gw.upstreams)
                return self._send(200 if ok else 503, {"healthy": ok})
            if path == "/gateway/stats":
                return self._send(200, gw.stats())
            if path == "/v1/models":
                return self._send(200, {"object": "list", "data": [
                    {"id": gw.served_name, "object": "model", "owned_by": "harness2-local", "root": gw.revision}]})
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 64 * 1024 * 1024:
                return self._reject(400, "missing or oversized body", rid)
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw)
            except ValueError:
                return self._reject(400, "body is not JSON", rid)
            if body.get("model") != gw.served_name:
                return self._reject(403, f"model {body.get('model')!r} is not the served local model {gw.served_name!r}", rid)
            if gw.request_cap is not None and gw.counts["requests"] >= gw.request_cap:
                return self._reject(429, f"gateway request cap {gw.request_cap} reached", rid)
            stream = bool(body.get("stream"))
            if stream:
                so = dict(body.get("stream_options") or {})
                so["include_usage"] = True
                body["stream_options"] = so
            need = estimate_tokens(body)
            deadline = time.monotonic() + gw.queue_timeout
            t_queue = time.monotonic()
            if not gw.sem.acquire(timeout=gw.queue_timeout):
                gw.counts["queued_503"] += 1
                return self._reject(503, "local inference saturated (max concurrent requests)", rid)
            try:
                if not gw.acquire_tokens(need, deadline):
                    gw.counts["queued_503"] += 1
                    return self._reject(503, "local inference saturated (max inflight tokens)", rid)
                try:
                    self._forward(body, stream, rid, need, time.monotonic() - t_queue)
                finally:
                    gw.release_tokens(need)
            finally:
                gw.sem.release()

        def _forward(self, body: dict, stream: bool, rid: str, need: int, queued_s: float) -> None:
            gw.counts["requests"] += 1
            payload = json.dumps(body).encode()
            tried: list[str] = []
            for _attempt in range(2):
                u = gw.pick()
                if u is None:
                    return self._reject(503, "no healthy local endpoint (no fallback exists)", rid)
                tried.append(u.st.name)
                t0 = time.monotonic()
                conn = http.client.HTTPConnection(u.host, u.port, timeout=1800)
                try:
                    conn.request("POST", urlsplit(self.path).path, body=payload, headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {u.st.api_key}",
                        "Accept": "text/event-stream" if stream else "application/json"})
                    resp = conn.getresponse()
                except (ConnectionError, OSError) as exc:
                    u.failures += 1
                    u.healthy = False
                    gw.release(u)
                    conn.close()
                    gw.log({"ts": time.time(), "id": rid, "replica": u.st.name, "connect_error": str(exc)})
                    continue  # nothing was sent upstream successfully; try another LOCAL replica
                usage, ttft, status = {}, None, resp.status
                try:
                    self.send_response(resp.status)
                    self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
                    self.send_header("Connection", "close")
                    self.send_header("X-Harness2-Replica", u.st.name)
                    self.end_headers()
                    if stream:
                        buf = b""
                        while True:
                            chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
                            if not chunk:
                                break
                            if ttft is None:
                                ttft = time.monotonic() - t0
                            self.wfile.write(chunk)
                            self.wfile.flush()
                            buf = (buf + chunk)[-65536:]
                        for line in buf.decode(errors="replace").splitlines():
                            if line.startswith("data: {") and '"usage"' in line:
                                try:
                                    usage = json.loads(line[6:]).get("usage") or usage
                                except ValueError:
                                    pass
                    else:
                        data = resp.read()
                        self.wfile.write(data)
                        try:
                            usage = json.loads(data).get("usage") or {}
                        except ValueError:
                            pass
                except (BrokenPipeError, ConnectionResetError) as exc:
                    status = f"client_disconnect:{type(exc).__name__}"
                finally:
                    conn.close()
                    gw.release(u)
                ok = isinstance(status, int) and status < 400
                gw.counts["ok" if ok else "errors"] += 1
                gw.counts["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
                gw.counts["completion_tokens"] += int(usage.get("completion_tokens") or 0)
                gw.log({
                    "ts": time.time(), "id": rid, "replica": u.st.name, "uuids": u.st.uuids,
                    "model": gw.served_name, "revision": gw.revision, "stream": stream,
                    "status": status, "latency_s": round(time.monotonic() - t0, 3),
                    "ttft_s": round(ttft, 3) if ttft is not None else None,
                    "queued_s": round(queued_s, 3), "est_tokens": need,
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                    "n_tools": len(body.get("tools") or []), "cost_usd": 0.0,
                    "sampling": {k: body.get(k) for k in ("temperature", "top_p", "top_k", "max_tokens",
                                                          "max_completion_tokens", "seed") if k in body},
                })
                return None
            return self._reject(503, f"local replicas unreachable: {tried}", rid)

    return H


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        req, _ = super().get_request()
        return req, ("uds", 0)


def serve(args) -> int:
    states = [S.load_state(n) for n in args.servers] if args.servers else [
        s for s in S.list_states() if s.status == "running"]
    states = [s for s in states if s.status == "running"]
    gw = Gateway(states, max_requests=args.max_concurrent_requests,
                 max_inflight_tokens=args.max_inflight_tokens, queue_timeout=args.queue_timeout,
                 events=args.events, request_cap=args.request_cap)
    gw.refresh()
    if not any(u.healthy for u in gw.upstreams):
        print("ERROR: no healthy local upstream; refusing to start", file=sys.stderr)
        return 2
    handler = make_handler(gw)
    servers = []
    if args.unix_socket:
        args.unix_socket.parent.mkdir(parents=True, exist_ok=True)
        args.unix_socket.unlink(missing_ok=True)
        old = os.umask(0o177)
        try:
            servers.append(UnixHTTPServer(str(args.unix_socket), handler))
        finally:
            os.umask(old)
    if args.port:
        S.check_bind_host(args.host, allow_private=args.allow_private_bind)
        servers.append(ThreadingHTTPServer((args.host, args.port), handler))
    if not servers:
        print("ERROR: give --unix-socket and/or --port", file=sys.stderr)
        return 2
    threading.Thread(target=gw.health_loop, daemon=True).start()
    for srv in servers:
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    def shutdown(*_):
        gw.stop.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    info = {"pid": os.getpid(), "served_model": gw.served_name, "upstreams": [u.st.name for u in gw.upstreams],
            "unix_socket": str(args.unix_socket) if args.unix_socket else None,
            "tcp": f"http://{args.host}:{args.port}/v1" if args.port else None, "events": str(args.events)}
    if args.ready_file:
        args.ready_file.write_text(json.dumps(info) + "\n")
    print(json.dumps(info), flush=True)
    gw.stop.wait()
    for srv in servers:
        srv.shutdown()
    if args.unix_socket:
        args.unix_socket.unlink(missing_ok=True)
    summary = gw.stats()
    if args.summary:
        args.summary.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary), flush=True)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="harness2-qwen gateway", description=__doc__)
    p.add_argument("--servers", nargs="*", help="server names (default: all running)")
    p.add_argument("--unix-socket", type=Path)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--allow-private-bind", action="store_true")
    p.add_argument("--max-concurrent-requests", type=int, default=8)
    p.add_argument("--max-inflight-tokens", type=int, default=262_144)
    p.add_argument("--queue-timeout", type=float, default=600)
    p.add_argument("--request-cap", type=int)
    p.add_argument("--events", type=Path, required=True)
    p.add_argument("--summary", type=Path)
    p.add_argument("--ready-file", type=Path)
    return p


def main(argv=None) -> int:
    return serve(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
