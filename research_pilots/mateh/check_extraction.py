"""Conservative extraction; source heuristics do not authorize arbitrary host execution."""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass

from .io import digest

COMPATIBILITY = (
    "COMPATIBLE",
    "INCOMPATIBLE_SCHEMA",
    "DEPENDS_ON_LIVE_EXECUTION",
    "MODIFIES_ARTIFACT",
    "UNSAFE_TO_RUN",
    "UNKNOWN",
)


@dataclass(frozen=True)
class Checker:
    path: str
    source: str
    source_hash: str
    compatibility: str
    reason: str
    semantics: str | None = None
    origin: str = "CANDIDATE_AUTHORED"
    permitted: bool = False
    artifact_schema: str | None = None

    def to_dict(self):
        return asdict(self)


def extract(
    path: str,
    source: str,
    *,
    semantics=None,
    permitted=False,
    origin="CANDIDATE_AUTHORED",
    artifact_schema=None,
) -> Checker:
    def result(status, reason):
        return Checker(
            path,
            source,
            digest(source),
            status,
            reason,
            semantics,
            origin,
            permitted,
            artifact_schema,
        )

    if not path.endswith(".py"):
        return result("UNKNOWN", "Only Python artifact-path checker contracts are supported")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return result("UNKNOWN", "Invalid Python source")
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(a.name.split(".")[0] for a in node.names)
        if isinstance(node, ast.ImportFrom):
            imports.add((node.module or "").split(".")[0])
    if imports - {"sys", "json", "pathlib", "csv", "math", "re", "zipfile", "decimal"}:
        return result("UNSAFE_TO_RUN", "Imports outside the restricted artifact-check allowlist")
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    for call in calls:
        name = getattr(call.func, "attr", getattr(call.func, "id", ""))
        if name in {
            "write_text",
            "write_bytes",
            "unlink",
            "rename",
            "replace",
            "mkdir",
            "rmdir",
            "touch",
            "truncate",
            "chmod",
            "symlink_to",
            "extractall",
            "extract",
        }:
            return result("MODIFIES_ARTIFACT", f"Mutation call: {name}")
        if name in {
            "eval",
            "exec",
            "compile",
            "__import__",
            "getattr",
            "setattr",
            "globals",
            "locals",
        }:
            return result("UNSAFE_TO_RUN", f"Dynamic operation: {name}")
        if name in {"open", "write"}:
            modes = call.args if isinstance(call.func, ast.Attribute) else call.args[1:]
            modes = list(modes) + [k.value for k in call.keywords if k.arg == "mode"]
            if name == "write" or any(
                isinstance(x, ast.Constant)
                and isinstance(x.value, str)
                and any(m in x.value for m in ("w", "a", "+", "x"))
                for x in modes
            ):
                return result("MODIFIES_ARTIFACT", "Possible writable file operation")
    if any(x in source for x in ("sessionID", "gateway", "os.environ", "input(")):
        return result("DEPENDS_ON_LIVE_EXECUTION", "Requires live session/environment")
    if "sys.argv[1]" not in source or "json.dumps" not in source or '"score"' not in source:
        return result("UNKNOWN", "No explicit artifact-directory -> JSON score contract")
    return result(
        "COMPATIBLE", "Artifact path and JSON result interface; execution still sandboxed"
    )


def compatible(checker: Checker, schema: str | None):
    if checker.compatibility != "COMPATIBLE":
        return checker.compatibility
    if checker.artifact_schema and schema != checker.artifact_schema:
        return "INCOMPATIBLE_SCHEMA"
    return "COMPATIBLE"
