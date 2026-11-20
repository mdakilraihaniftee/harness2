"""Level-2 smoke test for a local OpenAI-compatible Qwen endpoint (direct server or gateway).

Checks: /v1/models identity, plain chat, usage metadata, tool-call generation with valid JSON
arguments, tool-result continuation, forced tool choice, streamed tool calls, long-context
needle retrieval, over-limit rejection and wrong-model rejection.  A plain completion alone is
never counted as agentic success.  Writes a JSON report; exit 0 only if every check passes.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

TOOLS = [
    {"type": "function", "function": {
        "name": "get_weather",
        "description": "Get the current temperature in Celsius for a city.",
        "parameters": {"type": "object", "properties": {
            "city": {"type": "string", "description": "City name"}}, "required": ["city"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Write text content to a file path.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
]


class Client:
    def __init__(self, base_url: str, api_key: str | None, unix_socket: str | None = None):
        self.base = base_url.rstrip("/")
        self.key = api_key
        self.uds = unix_socket

    def _open(self, req, timeout):
        if self.uds:
            import http.client
            import socket

            class C(http.client.HTTPConnection):
                def connect(s):  # noqa: N805
                    s.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.sock.settimeout(timeout)
                    s.sock.connect(self.uds)

            from urllib.parse import urlsplit

            c = C("localhost", timeout=timeout)
            c.request(req.get_method(), urlsplit(req.full_url).path, body=req.data, headers=dict(req.header_items()))
            r = c.getresponse()
            return r.status, r.read()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 300):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Content-Type", "application/json")
        if self.key:
            req.add_header("Authorization", f"Bearer {self.key}")
        t0 = time.monotonic()
        code, raw = self._open(req, timeout)
        dt = time.monotonic() - t0
        if body and body.get("stream"):
            return code, raw.decode(errors="replace"), dt
        try:
            return code, json.loads(raw), dt
        except ValueError:
            return code, {"raw": raw[:500].decode(errors="replace")}, dt


def run(client: Client, model: str, *, context: int) -> list[dict]:
    results = []

    def check(name, fn):
        t0 = time.monotonic()
        try:
            ok, detail = fn()
        except Exception as exc:  # report, never crash the suite
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        results.append({"check": name, "pass": bool(ok), "seconds": round(time.monotonic() - t0, 2),
                        "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {str(detail)[:160]}", flush=True)

    def models():
        code, p, _ = client.call("GET", "/models")
        ids = [m["id"] for m in p.get("data", [])]
        return code == 200 and model in ids, {"ids": ids}

    def chat():
        code, p, dt = client.call("POST", "/chat/completions", {
            "model": model, "temperature": 0, "max_tokens": 32,
            "messages": [{"role": "user", "content": "Reply with exactly: LOCAL-QWEN-OK"}]})
        text = p["choices"][0]["message"]["content"]
        u = p.get("usage") or {}
        return code == 200 and "LOCAL-QWEN-OK" in text and u.get("completion_tokens", 0) > 0, {
            "text": text, "usage": u, "latency_s": round(dt, 2), "model": p.get("model")}

    convo = [{"role": "system", "content": "You are a tool-using assistant. Use tools when needed."},
             {"role": "user", "content": "What is the temperature in Rochester right now? Use the tool."}]
    state = {}

    def tool_call():
        code, p, dt = client.call("POST", "/chat/completions", {
            "model": model, "temperature": 0, "max_tokens": 256, "messages": convo,
            "tools": TOOLS, "tool_choice": "auto"})
        msg = p["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        if not calls:
            return False, {"message": msg}
        fn = calls[0]["function"]
        args = json.loads(fn["arguments"])
        state["msg"], state["call"] = msg, calls[0]
        return (fn["name"] == "get_weather" and "rochester" in args.get("city", "").lower()
                and p["choices"][0]["finish_reason"] == "tool_calls"), {
            "name": fn["name"], "arguments": args, "finish_reason": p["choices"][0]["finish_reason"],
            "latency_s": round(dt, 2)}

    def continuation():
        call = state["call"]
        msgs = convo + [state["msg"], {"role": "tool", "tool_call_id": call["id"],
                                       "content": json.dumps({"city": "Rochester", "celsius": -3.5})}]
        code, p, _ = client.call("POST", "/chat/completions", {
            "model": model, "temperature": 0, "max_tokens": 128, "messages": msgs, "tools": TOOLS})
        text = p["choices"][0]["message"].get("content") or ""
        return code == 200 and "-3.5" in text and not p["choices"][0]["message"].get("tool_calls"), {"text": text}

    def forced():
        code, p, _ = client.call("POST", "/chat/completions", {
            "model": model, "temperature": 0, "max_tokens": 300, "tools": TOOLS,
            "tool_choice": {"type": "function", "function": {"name": "write_file"}},
            "messages": [{"role": "user", "content": "Save the text 'hello harness' to notes.txt"}]})
        calls = p["choices"][0]["message"].get("tool_calls") or []
        args = json.loads(calls[0]["function"]["arguments"]) if calls else {}
        return bool(calls) and calls[0]["function"]["name"] == "write_file" and args.get("path", "").endswith(
            "notes.txt") and "hello harness" in args.get("content", ""), {"arguments": args}

    def streamed_tool():
        code, raw, dt = client.call("POST", "/chat/completions", {
            "model": model, "temperature": 0, "max_tokens": 256, "messages": convo, "tools": TOOLS,
            "stream": True, "stream_options": {"include_usage": True}})
        name, argbuf, usage, finish = "", "", None, None
        for line in raw.splitlines():
            if not line.startswith("data: {"):
                continue
            ev = json.loads(line[6:])
            if ev.get("usage"):
                usage = ev["usage"]
            for ch in ev.get("choices", []):
                finish = ch.get("finish_reason") or finish
                for tc in (ch.get("delta") or {}).get("tool_calls") or []:
                    f = tc.get("function") or {}
                    name = f.get("name") or name
                    argbuf += f.get("arguments") or ""
        args = json.loads(argbuf) if argbuf else {}
        return code == 200 and name == "get_weather" and "city" in args and usage is not None, {
            "name": name, "arguments": args, "finish_reason": finish, "usage": usage, "latency_s": round(dt, 2)}

    def long_context():
        filler_unit = "The harness log line records an uneventful step with no anomalies. "
        n = max(1, int(context * 0.55 * 4 / len(filler_unit)))  # ~55 % of the window
        half = n // 2
        doc = filler_unit * half + "The secret verification code is MAGENTA-4471. " + filler_unit * (n - half)
        code, p, dt = client.call("POST", "/chat/completions", {
            "model": model, "temperature": 0, "max_tokens": 24,
            "messages": [{"role": "user", "content": doc + "\n\nWhat is the secret verification code? Answer with the code only."}]},
            timeout=600)
        if code != 200:
            return False, {"status": code, "body": p}
        text = p["choices"][0]["message"]["content"]
        return "MAGENTA-4471" in text, {"prompt_tokens": p["usage"]["prompt_tokens"], "text": text,
                                         "latency_s": round(dt, 2)}

    def over_limit():
        doc = "word " * int(context * 1.3)
        code, p, _ = client.call("POST", "/chat/completions", {
            "model": model, "max_tokens": 16, "messages": [{"role": "user", "content": doc}]}, timeout=600)
        return code == 400, {"status": code, "error": str(p)[:200]}

    def wrong_model():
        code, p, _ = client.call("POST", "/chat/completions", {
            "model": "openrouter/qwen/qwen3-coder-flash", "max_tokens": 4,
            "messages": [{"role": "user", "content": "hi"}]})
        return code in (400, 403, 404), {"status": code, "error": str(p)[:200]}

    for name, fn in (("models_identity", models), ("plain_chat_and_usage", chat),
                     ("tool_call_generation", tool_call), ("tool_result_continuation", continuation),
                     ("forced_tool_choice", forced), ("streamed_tool_call", streamed_tool),
                     ("long_context_needle", long_context), ("over_limit_rejected", over_limit),
                     ("wrong_model_rejected", wrong_model)):
        if name == "tool_result_continuation" and "call" not in state:
            results.append({"check": name, "pass": False, "detail": "skipped: no tool call"})
            continue
        check(name, fn)
    return results


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="harness2-qwen smoke", description=__doc__)
    p.add_argument("--server", help="Harness² server name (reads its state file)")
    p.add_argument("--base-url")
    p.add_argument("--unix-socket", help="talk to the gateway socket instead of TCP")
    p.add_argument("--model")
    p.add_argument("--context", type=int, default=32768)
    p.add_argument("--report", type=Path)
    a = p.parse_args(argv)
    key = None
    if a.server:
        from .server import load_state

        st = load_state(a.server)
        base, model, key, ctx = st.base_url, st.served_name, st.api_key, st.max_model_len
    else:
        base, model, ctx = a.base_url or "http://localhost/v1", a.model, a.context
        if not model:
            p.error("--model is required without --server")
    from .guard import check_endpoint_url

    if not a.unix_socket:
        check_endpoint_url(base)
    client = Client(base, key, a.unix_socket)
    results = run(client, model, context=ctx)
    report = {"base_url": base if not a.unix_socket else f"unix:{a.unix_socket}", "model": model,
              "context": ctx, "passed": sum(r["pass"] for r in results), "total": len(results),
              "results": results, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        a.report.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']}/{report['total']} checks passed")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
