"""Original strict protocol and independent behavior; no outcome-directed prompt changes."""

from __future__ import annotations

import re

from research_pilots.phase4.decision import parse_decision

from .io import digest

CLARIFICATION = """\n\nOutput protocol clarification (format only): Reply with one literal <notes>...</notes>
block. If the harness is unchanged, include KEEP_BASE inside the block; if per-edit lines are
required, use `dropped -> <edit> -> <evidence>` in addition to KEEP_BASE. If the harness changes,
use one line per decision: `kept|revised|dropped -> <edit> -> <evidence>` with exactly one verb
on each line. Do not use KEEP_BASE for a changed harness. This clarifies output syntax only.
"""


def account(
    text,
    *,
    changed,
    fell_back=False,
    step_exhausted=False,
    completed=True,
    matches_candidates=(),
    merge_evidence=False,
):
    strict = parse_decision(text, tree_changed=changed)
    if fell_back:
        behavior = "OPERATIONAL_FALLBACK"
    elif step_exhausted:
        behavior = "STEP_EXHAUSTED"
    elif not completed:
        behavior = "UNKNOWN"
    elif strict == "KEEP_BASE":
        behavior = "EXPLICIT_VALID_KEEP"
    elif strict == "EDIT_OR_MERGE":
        behavior = "EXPLICIT_VALID_MERGE" if merge_evidence else "EXPLICIT_VALID_EDIT"
    elif text.strip() and (changed or re.search(r"\b(?:keep|unchanged|retain|base)\b", text, re.I)):
        behavior = "PROTOCOL_INVALID_INTERPRETABLE"
    else:
        behavior = "UNKNOWN"
    return {
        "original_strict_decision": strict,
        "strict_valid": strict != "INVALID" and not fell_back and not step_exhausted and completed,
        "behavior": behavior,
        "tree_changed": changed,
        "operational_fallback": fell_back,
        "step_exhausted": step_exhausted,
        "tool_execution_completed": completed,
        "matches_candidates": list(matches_candidates),
    }


def prompt_record(original, protocol):
    effective = original + (CLARIFICATION if protocol == "clarified-v1" else "")
    return effective, {
        "protocol": protocol,
        "original_prompt_hash": digest(original),
        "effective_prompt_hash": digest(effective),
    }


def assert_context_safe(root):
    from harness2.core.context import GRADER_VERDICT_MARKERS, assert_no_grader_verdicts

    assert_no_grader_verdicts(
        root,
        markers=GRADER_VERDICT_MARKERS
        + (
            '"hidden_utility"',
            '"expected_utility"',
            "pave_hidden_state",
            "cite_reference",
        ),
    )
