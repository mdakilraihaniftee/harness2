"""Install an idempotent, opt-in hook-boundary overlay in the pinned OpenCode checkout."""

from __future__ import annotations

import argparse
from pathlib import Path

from harness2 import config

from .io import digest, save

MARKER = 'import { matehBoundary } from "./mateh-boundary"'


def patched(text):
    if MARKER in text:
        return text
    # Native tools and MCP tools each have a distinct invocation shape.
    native = """                yield* plugin.trigger(
                  "tool.execute.after",
                  { tool: item.id, sessionID: ctx.sessionID, callID: ctx.callID, args },
                  output,
                )"""
    mcp = """              yield* plugin.trigger(
                "tool.execute.after",
                { tool: key, sessionID: ctx.sessionID, callID: opts.toolCallId, args },
                result,
              )"""
    task = """      yield* plugin.trigger(
        "tool.execute.after",
        { tool: TaskTool.id, sessionID, callID: part.id, args: taskArgs },
        result,
      )"""
    for anchor in (native, mcp, task):
        if text.count(anchor) != 1:
            raise ValueError("OpenCode boundary changed; inspect pinned source before installing")
    for anchor, identity, obj, indent in (
        (
            native,
            "{ tool: item.id, sessionID: ctx.sessionID, callID: ctx.callID }",
            "output",
            "                ",
        ),
        (
            mcp,
            "{ tool: key, sessionID: ctx.sessionID, callID: opts.toolCallId }",
            "result",
            "              ",
        ),
        (task, "{ tool: TaskTool.id, sessionID, callID: part.id }", "result", "      "),
    ):
        before = f'{indent}matehBoundary({identity}, {obj}, "raw")\n'
        after = f'\n{indent}matehBoundary({identity}, {obj}, "visible")'
        text = text.replace(anchor, before + anchor + after)
    return MARKER + "\n" + text


def install(root: Path, record: Path):
    prompt = root / "packages/opencode/src/session/prompt.ts"
    helper = prompt.with_name("mateh-boundary.ts")
    original = prompt.read_text()
    effective = patched(original)
    content = Path(__file__).with_name("boundary.ts").read_text()
    if helper.exists() and "Opt-in research recorder" not in helper.read_text():
        raise ValueError("refusing to replace an unrelated boundary helper")
    if not record.exists():
        save(
            record,
            {
                "pre_install_hash": digest(original),
                "effective_hash": digest(effective),
                "helper_hash": digest(content),
                "opt_in": "MATEH_BOUNDARY_DIR",
                "recording_scope": "native tools, MCP tools, task-tool returns; successful returns only",
            },
        )
    helper.write_text(content)
    prompt.write_text(effective)
    return {"effective_hash": digest(effective), "enabled_by_default": False}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--opencode", type=Path, default=config.OPENCODE_DIR)
    p.add_argument("--record", type=Path, required=True)
    a = p.parse_args(argv)
    print(install(a.opencode, a.record))


if __name__ == "__main__":
    main()
