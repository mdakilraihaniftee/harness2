"""Producer lineage. Temporal continuation is evidence, never a causal assertion."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .io import digest, load, save

PRODUCERS = {
    "RAW_EXTERNAL_TOOL_RESPONSE",
    "AGENT_NARRATION",
    "HARNESS_SCRIPT",
    "MIDDLEWARE_PLUGIN",
    "GUARDRAIL",
    "VERIFICATION_CHECKER",
    "TASK_DERIVED_VALIDATION",
    "INDEPENDENT_EXTERNAL_RECORD",
    "UNKNOWN",
}


@dataclass
class Observation:
    observation_id: str
    experiment_id: str
    task_id: str
    execution_id: str
    harness_hash: str
    candidate_id: str
    step_index: int
    producer_type: str = "UNKNOWN"
    producer_identity: str | None = None
    producer_component: str | None = None
    producer_version_hash: str | None = None
    raw_source_ids: list[str] = field(default_factory=list)
    parent_observation_ids: list[str] = field(default_factory=list)
    observation_kind: str = "UNKNOWN"
    content_hash: str = ""
    candidate_modified_producer: bool | None = None
    replayable_post_hoc: bool | None = None
    in_loop_observation: bool | None = None
    agent_received: bool | None = None
    continuation_observed: bool = False
    caused_agent_continuation: bool | None = None
    later_artifact_change_observed: bool | None = None
    artifact_reference: str | None = None
    trace_reference: str | None = None
    lineage_status: str = "UNKNOWN"
    raw_vs_visible_changed: bool | None = None
    artifact_snapshot: dict | None = None
    timestamp: int | None = None
    invoked_components: list[str] = field(default_factory=list)


class Evidence:
    def __init__(self, **identity):
        self.identity = identity
        self.observations: list[Observation] = []

    def add(self, content, *, producer_type="UNKNOWN", parents=(), source_key=None, **fields):
        if producer_type not in PRODUCERS:
            raise ValueError(producer_type)
        known = {o.observation_id: o for o in self.observations}
        if any(p not in known for p in parents):
            raise ValueError("parent is absent; do not invent lineage")
        independent = producer_type in {"RAW_EXTERNAL_TOOL_RESPONSE", "INDEPENDENT_EXTERNAL_RECORD"}
        h = digest(content)
        oid = digest([self.identity, len(self.observations), h, source_key])
        sources = sorted({s for p in parents for s in known[p].raw_source_ids})
        if independent and not parents:
            # Same source_key and execution -> stable source across copies, even if rendering changes.
            sources = [digest([self.identity.get("execution_id"), source_key or oid])]
        obs = Observation(
            **self.identity,
            observation_id=oid,
            step_index=len(self.observations),
            producer_type=producer_type,
            content_hash=h,
            parent_observation_ids=list(parents),
            raw_source_ids=sources,
            **fields,
        )
        self.observations.append(obs)
        return obs

    def write(self, path):
        save(Path(path), [asdict(o) for o in self.observations])


def ingest(
    stream: Path, boundary: Path | None, *, identity: dict, tree: dict, modified: set[str]
) -> Evidence:
    evidence = Evidence(**identity)
    pairs = {}
    visible_snapshots = {}
    if boundary and boundary.is_dir():
        for p in sorted(boundary.glob("*.json")):
            event = load(p)
            if event.get("contentJSON") and digest(event["contentJSON"].encode()) != event.get(
                "contentHash"
            ):
                raise ValueError("raw boundary content hash mismatch")
            if event.get("phase") == "visible":
                visible_snapshots[(event.get("sessionID"), event.get("callID"))] = event
            if event.get("phase") == "raw":
                pairs[(event.get("sessionID"), event.get("callID"))] = (
                    {
                        "raw": event.get("content"),
                        "snapshot": event.get("artifactSnapshot"),
                        "timestamp": event.get("timestamp"),
                    },
                    p,
                )
    events = []
    for line in stream.read_text(errors="replace").splitlines() if stream.is_file() else []:
        try:
            import json

            ev = json.loads(line)
            if isinstance(ev, dict):
                events.append(ev)
        except ValueError:
            continue
    for i, event in enumerate(events):
        part = event.get("part") or {}
        kind = part.get("type") or event.get("type")
        if kind not in ("text", "tool", "tool_use"):
            continue
        later = any(
            (x.get("part", {}).get("type") or x.get("type"))
            in ("text", "tool", "tool_use", "step_start", "step-start")
            for x in events[i + 1 :]
        )
        if kind == "text":
            # Broad temporal ancestry, not a claim that every earlier observation was summarized.
            evidence.add(
                part.get("text", ""),
                producer_type="AGENT_NARRATION",
                parents=[o.observation_id for o in evidence.observations[-1:]],
                observation_kind="NARRATION",
                trace_reference=f"{stream}:{i + 1}",
                lineage_status="TEMPORAL_ONLY",
            )
            continue
        key = (part.get("sessionID"), part.get("callID"))
        state = part.get("state") or {}
        if state.get("status") not in ("completed", "error"):
            continue
        args = state.get("input") or {}
        invoked = [
            p
            for p in tree
            if p.startswith(("scripts/", "skills/"))
            and not p.endswith(".md")
            and part.get("tool") == "bash"
            and re.search(
                r"(?:^|[\s/])python(?:3(?:\.\d+)?)?\s+(?:-\w+\s+)*['\"]?" + re.escape(p),
                str(args.get("command", "")),
            )
        ]
        source = pairs.get(key)
        parents = []
        if source:
            raw, ref = source
            producer = "HARNESS_SCRIPT" if invoked else "RAW_EXTERNAL_TOOL_RESPONSE"
            # Script stdout is raw at the middleware boundary but not an independent external source.
            o = evidence.add(
                raw.get("raw"),
                producer_type=producer,
                source_key=list(key),
                observation_kind="PRE_PLUGIN_TOOL_RESULT",
                producer_component=invoked[0] if len(invoked) == 1 else str(part.get("tool")),
                producer_version_hash=digest(tree[invoked[0]]) if len(invoked) == 1 else None,
                candidate_modified_producer=bool(set(invoked) & modified),
                trace_reference=str(ref),
                lineage_status="CAPTURED_BOUNDARY",
                artifact_snapshot=raw.get("snapshot"),
                timestamp=raw.get("timestamp"),
                in_loop_observation=True,
                continuation_observed=later,
            )
            parents = [o.observation_id]
        plugins = [p for p in tree if p.startswith("plugin/") and "tool.execute.after" in tree[p]]
        producer = "MIDDLEWARE_PLUGIN" if source and plugins else "UNKNOWN"
        component = plugins[0] if len(plugins) == 1 else None
        evidence.add(
            state.get("output", state.get("error")),
            producer_type=producer,
            parents=parents,
            producer_component=component,
            producer_version_hash=digest(tree[component]) if component else None,
            candidate_modified_producer=bool(set(plugins) & modified) if source else None,
            observation_kind="AGENT_VISIBLE_TOOL_RESULT",
            in_loop_observation=True,
            agent_received=None,
            continuation_observed=later,
            trace_reference=f"{stream}:{i + 1}",
            lineage_status="HOOK_CHAIN" if source else "RAW_UNAVAILABLE",
            raw_vs_visible_changed=(
                digest(source[0]["raw"]) != digest(visible_snapshots[key].get("content"))
            )
            if source and key in visible_snapshots
            else None,
            invoked_components=invoked,
            artifact_snapshot=source[0].get("snapshot") if source else None,
            timestamp=source[0].get("timestamp") if source else None,
        )
    snapshots = (
        [
            (load(p).get("timestamp", 0), load(p).get("artifactSnapshot"))
            for p in boundary.glob("*.json")
        ]
        if boundary and boundary.is_dir()
        else []
    )
    for observation in evidence.observations:
        snapshot = observation.artifact_snapshot
        if snapshot and snapshot.get("status") == "CAPTURED":
            # This establishes later change only, never responsibility for that change.
            observation.later_artifact_change_observed = any(
                other
                and other.get("status") == "CAPTURED"
                and other.get("files") != snapshot.get("files")
                for timestamp, other in snapshots
                if timestamp > (observation.timestamp or 0)
            )
    return evidence
