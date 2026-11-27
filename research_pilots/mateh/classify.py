"""Conservative deterministic edit taxonomy with inspectable evidence."""

from __future__ import annotations

import argparse
import re
from dataclasses import asdict
from pathlib import Path

from research_pilots.bundles import FileEdit

from .io import load, save

ROLES = (
    "BEHAVIOR_ONLY",
    "POST_HOC_MEASUREMENT",
    "IN_LOOP_MEASUREMENT",
    "MIXED_OR_COUPLED",
    "UNKNOWN",
)
CHECK = re.compile(r"\b(?:assert|verify|validate|checker|verification|verdict|is_valid)\b", re.I)


def classify_edit(edit: FileEdit, observations=(), *, replay_compatible: bool = False) -> dict:
    path, body = edit.path, edit.after or edit.before or ""
    if path.startswith("plugin/"):
        target = "MIDDLEWARE_PLUGIN"
    elif path == "guardrails.md":
        target = "GUARDRAIL"
    elif path.startswith("tool_descriptions/"):
        target = "TOOL_GUIDANCE"
    elif path.startswith("skills/") and path.endswith(".md"):
        target = "SKILL_OR_DOMAIN_INSTRUCTIONS"
    elif path in ("systemprompt.md", "AGENTS.md", "LongTermMEMORY.md"):
        target = "SYSTEM_OR_AGENT_INSTRUCTIONS"
    elif path.endswith((".py", ".sh", ".ts", ".js")):
        target = "VERIFICATION_SCRIPT" if CHECK.search(body) else "OTHER_EXECUTABLE_LOGIC"
    else:
        target = "UNKNOWN_COMPONENT"
    if replay_compatible and path.endswith(".py"):
        target = "VERIFICATION_SCRIPT"
    refs = [
        o
        for o in observations
        if o.get("producer_component") == path or path in o.get("invoked_components", [])
    ]
    in_loop = any(o.get("in_loop_observation") or o.get("continuation_observed") for o in refs)
    hook = bool(re.search(r"[\"']tool\.execute\.after[\"']", body))
    checks = bool(CHECK.search(body))
    reasons = []
    if target == "UNKNOWN_COMPONENT" or not body:
        role = "UNKNOWN"
        reasons.append("Insufficient source or unsupported component")
    elif hook:
        role = "IN_LOOP_MEASUREMENT" if in_loop else "MIXED_OR_COUPLED"
        reasons.append(
            "Registers observation hook; execution verified"
            if in_loop
            else "Registers observation hook; hook invocation not demonstrated"
        )
    elif replay_compatible:
        role = "IN_LOOP_MEASUREMENT" if in_loop else "POST_HOC_MEASUREMENT"
        reasons.append("Restricted checker interface confirmed")
    elif checks:
        role = "IN_LOOP_MEASUREMENT" if in_loop else "MIXED_OR_COUPLED"
        reasons.append("Verification language is a heuristic; post-hoc independence unproven")
    else:
        role = "BEHAVIOR_ONLY"
        reasons.append("No demonstrated change to observation mechanism")
    dynamic = (
        "IN_LOOP_OBSERVED"
        if in_loop
        else ("POST_HOC_REPLAYABLE" if replay_compatible else "UNKNOWN")
    )
    if in_loop and replay_compatible:
        dynamic = "MIXED"
    return {
        **asdict(edit),
        "target": target,
        "role": role,
        "dynamic_class": dynamic,
        "reasons": reasons,
        "observation_ids": [o["observation_id"] for o in refs],
        "causal_influence": None,
        "reviewer_label": None,
        "reviewer_disagreement": None,
        "uncertain": role in ("UNKNOWN", "MIXED_OR_COUPLED"),
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args(argv)
    rows = load(a.input)
    result = []
    for candidate in rows:
        candidate["classification"] = [classify_edit(FileEdit(**e)) for e in candidate["edits"]]
        result.append(candidate)
    save(a.output, result)
    print(f"classified {len(result)} candidate records")


if __name__ == "__main__":
    main()


def candidate_role(edits):
    roles = {e["role"] for e in edits}
    if not roles:
        return "UNKNOWN"
    if "MIXED_OR_COUPLED" in roles or len(roles - {"UNKNOWN"}) > 1:
        return "MIXED_OR_COUPLED"
    if "UNKNOWN" in roles:
        return "UNKNOWN"
    return next(iter(roles))
