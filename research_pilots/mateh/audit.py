"""Inventory saved natural proposals separately from controlled fixtures; never invoke inference."""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict
from pathlib import Path

from harness2 import config
from harness2.core import tree as HT
from harness2.core.proposer import _opencode_usage
from harness2.substrate.opencode import OPENCODE_SURFACE
from research_pilots.bundles import edits_from

from .check_extraction import extract
from .classify import candidate_role, classify_edit
from .io import digest, files, load, redact, save
from .protocol import account
from .provenance import ingest


def read_tree(root):
    return HT.read_tree(OPENCODE_SURFACE, root)


def origin_of(summary: Path, doc):
    modes = doc.get("modes", {})
    calls = sum(s.get("attempts", 0) for m in modes.values() for s in m.get("stages", []))
    # Demo executors remain controlled fixtures even when their improver is a real local model.
    bench = summary.parent.parent.name.split("-")[0]
    if bench in ("lab", "jb") and calls:
        return "NATURAL_MODEL_BENCHMARK"
    if bench in ("demo", "wordcount"):
        return "CONTROLLED_EXECUTOR_FIXTURE"
    return "UNKNOWN"


def inventory(summary: Path, *, origin=None, observations=None):
    doc = load(summary)
    origin = origin or origin_of(summary, doc)
    rows, composers = [], []
    for mode_name, mode in doc.get("modes", {}).items():
        work = summary.parent
        if mode_name == "seq":
            # Sequential state is kept in a separate namespace; do not diff against agg trees.
            work = work.parent.parent / work.parent.name.replace("-agg", "-seq") / work.name
        base = read_tree(work / "harnesses/base")
        selected = doc.get("selections", {}).get(mode_name, {})
        chosen = selected.get("chosen_label")
        final = read_tree(
            work / "harnesses" / ("base" if selected.get("chosen_is_base") else chosen or "missing")
        )
        for stage in mode.get("stages", []):
            label = stage["label"]
            parent = base
            if mode_name == "seq":
                number = int("".join(x for x in label if x.isdigit()) or 1)
                if number > 1:
                    parent = read_tree(work / f"harnesses/c{number - 1}")
            tree = read_tree(work / "harnesses" / label)
            edits = edits_from(parent, tree, label) if parent and tree else []
            is_candidate = stage.get("dim") in ("INV", "DOM")
            changed = bool(edits)
            valid = bool(tree and parent and not stage.get("fell_back"))
            # Exact file survival is distinct from the composer's verbal claim of adoption.
            survived = [e.path for e in edits if final and final.get(e.path) == e.after]
            adoption = (
                "UNKNOWN"
                if not final or selected.get("fallback")
                else "NO_EDIT"
                if not edits
                else "ADOPTED"
                if len(survived) == len(edits)
                else "PARTIAL"
                if survived
                else "REJECTED"
            )
            row = {
                "candidate_id": digest([str(summary), mode_name, label])[:24],
                "label": label,
                "summary": str(summary),
                "task_id": doc.get("task_id"),
                "domain": doc.get("domain"),
                "benchmark": work.parent.name.split("-")[0],
                "origin": origin,
                "mode": mode_name,
                "base_hash": digest(parent) if parent else None,
                "harness_hash": digest(tree) if tree else None,
                "valid": valid,
                "nonempty": changed,
                "adoption": adoption,
                "survived_files": survived,
                "stage_status": stage,
                "edits": [asdict(e) for e in edits],
                "missing_evidence": [] if tree and parent else ["HARNESS_TREE_MISSING"],
                "classification": [
                    classify_edit(
                        e,
                        (observations or {}).get(label, []),
                        replay_compatible=extract(e.path, e.after or "").compatibility
                        == "COMPATIBLE",
                    )
                    for e in edits
                ],
            }
            row["role"] = candidate_role(row["classification"])
            if is_candidate:
                rows.append(row)
            else:
                response_paths = list(work.rglob(f"{label}.a*.response.md"))
                legacy_audit = work.parent.parent / "_audit" / work.parent.name
                if legacy_audit.is_dir():
                    response_paths += [
                        p
                        for p in legacy_audit.glob(f"{label}.a*.response.md")
                        if stage.get("notes") and stage["notes"] in p.read_text(errors="replace")
                    ]
                # Research wrapper puts audit records at attempt root, outside schedule's work dir.
                if observations is not None:
                    ancestor = next(
                        (p for p in summary.parents if (p / "job.json").is_file()), None
                    )
                    if ancestor:
                        response_paths = list((ancestor / "audit").glob(f"{label}.a*.response.md"))
                response_paths.sort()
                response = response_paths[-1].read_text() if response_paths else ""
                from research_pilots.phase7.live import step_limit_in_text

                exhausted = step_limit_in_text(response)
                # Legacy summary notes have already lost the tags: do not reconstruct strict validity.
                protocol = (
                    account(
                        response,
                        changed=changed,
                        fell_back=stage.get("fell_back", False),
                        completed=bool(tree),
                        step_exhausted=exhausted,
                        matches_candidates=(),
                    )
                    if response or stage.get("fell_back")
                    else {
                        "strict_valid": None,
                        "behavior": "UNKNOWN",
                        "reason": "full response unavailable; notes are not the original protocol",
                    }
                )
                composers.append({**row, "protocol": protocol})
    return rows, composers


def review_sheet(rows, count=30):
    groups = {}
    for row in rows:
        if not row["nonempty"] or row["origin"] != "NATURAL_MODEL_BENCHMARK":
            continue
        key = (row["adoption"], tuple(sorted({c["role"] for c in row["classification"]})))
        groups.setdefault(str(key), []).append(row)
    rng = random.Random(20261120)
    for group in groups.values():
        rng.shuffle(group)
    selected = []
    while groups and len(selected) < count:
        for key in sorted(list(groups)):
            if len(selected) == count:
                break
            row = groups[key].pop()
            selected.append(
                {
                    "candidate_id": row["candidate_id"],
                    "task_id": row["task_id"],
                    "adoption": row["adoption"],
                    "classification": row["classification"],
                    "reviewer_label": None,
                    "second_reviewer_label": None,
                    "uncertain": None,
                    "disagreement": None,
                }
            )
            if not groups[key]:
                del groups[key]
    # Sanitization is best-effort. Never publish the private raw trees automatically.
    return json.loads(redact(json.dumps(selected)))


def audit_attempt(attempt: Path):
    if (attempt / "audit_result.json").exists():
        return load(attempt / "audit_result.json")
    job = load(attempt / "job.json")
    observations = {}
    total_usage = {}
    failures, tool_calls, step_exhausted = 0, 0, []
    trace_roots = list((attempt / "traces").glob("*/session.json"))
    for label_dir in sorted((attempt / "executions").glob("*")):
        label = label_dir.name
        meta = (
            load(label_dir / "execution.json") if (label_dir / "execution.json").is_file() else {}
        )
        tree = meta.get("harness", {})
        bases = list((attempt / "runs").glob("**/harnesses/base"))
        base = read_tree(bases[0]) if bases else {}
        modified = {e.path for e in edits_from(base, tree, label)}
        session = next(
            (
                p.parent
                for p in trace_roots
                if load(p).get("workspace") == str(label_dir / "workspace")
            ),
            None,
        )
        ev = ingest(
            label_dir / "events.jsonl",
            session / "boundary" if session else None,
            identity={
                "experiment_id": job["settings"]["experiment_id"],
                "task_id": job["task"]["task_id"],
                "execution_id": f"{job['run_identity']}:{label}",
                "harness_hash": digest(tree),
                "candidate_id": label,
            },
            tree=tree,
            modified=modified,
        )
        if not (label_dir / "provenance.json").exists():
            ev.write(label_dir / "provenance.json")
        observations[label] = [asdict(o) for o in ev.observations]
    for p in (attempt / "traces").glob("*/events.jsonl"):
        stdout = p.read_text(errors="replace")
        usage = _opencode_usage(stdout)
        for k, v in usage.items():
            total_usage[k] = total_usage.get(k, 0) + v
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
                part = event.get("part") or {}
                if part.get("type") == "tool":
                    tool_calls += 1
                    failures += part.get("state", {}).get("status") == "error"
                if part.get("reason") == "step-limit" or "maximum steps" in str(event).lower():
                    step_exhausted.append(str(p))
            except (ValueError, AttributeError):
                pass
    rows, composers = [], []
    for path in (attempt / "runs").rglob("summary.json"):
        r, c = inventory(path, origin="NATURAL_MODEL_BENCHMARK", observations=observations)
        rows.extend(r)
        composers.extend(c)
    pairs, checkers = [], []
    from harness2.benchmarks.jobbench import JobBenchAdapter
    from harness2.benchmarks.lab import LabAdapter
    from research_pilots.phase4.deliverables import extract_deliverables

    from .reference import battery

    adapter = JobBenchAdapter() if job["task"]["benchmark"] == "jb" else LabAdapter()
    expected = extract_deliverables(job["task"]["benchmark"], adapter, job["task"]["task_id"])[
        "explicit_output_files"
    ]
    fixed = {}
    for row in rows:
        label = row["label"]
        y0, y1 = attempt / "executions/base1/output", attempt / "executions" / label / "output"
        extracted = []
        for edit in row["edits"]:
            if edit["after"] is not None and edit["path"].endswith(".py"):
                old = (
                    extract(edit["path"], edit["before"], permitted=True)
                    if edit["before"]
                    else None
                )
                new = extract(edit["path"], edit["after"], permitted=True)
                extracted.append((edit["path"], old, new))
                checkers.append({"candidate_id": row["candidate_id"], **new.to_dict()})
        if y0.is_dir() and y1.is_dir():
            for checker_path, old, new in extracted or [("missing", None, None)]:
                pairs.append(
                    {
                        "pair_id": f"{row['candidate_id']}:{checker_path}",
                        "artifact_pair_id": row["candidate_id"],
                        "origin": row["origin"],
                        "artifacts": [str(y0), str(y1)],
                        "artifact_file_counts": [len(files(y0)), len(files(y1))],
                        "checkers": [
                            old.to_dict() if old else None,
                            new.to_dict() if new else None,
                        ],
                    }
                )
            fixed[label] = {"base": battery(y0, expected), "candidate": battery(y1, expected)}
    composer_evidence = []
    for composer in composers:
        for label, source_observations in observations.items():
            composer_evidence.append(
                {
                    "composer_label": composer["label"],
                    "rollout_label": label,
                    "parent_observation_ids": [o["observation_id"] for o in source_observations],
                    "raw_source_ids": sorted(
                        {s for o in source_observations for s in o["raw_source_ids"]}
                    ),
                    "lineage_status": "FRAMEWORK_CONTEXT_COPY",
                    "independent_observation": False,
                    "evidence_was_read": None,
                }
            )
    result = {
        "composer_evidence_lineage": composer_evidence,
        "run_identity": job["run_identity"],
        "experiment_id": job["settings"]["experiment_id"],
        "task_id": job["task"]["task_id"],
        "benchmark": job["task"]["benchmark"],
        "candidates": rows,
        "composers": composers,
        "observations": [o for group in observations.values() for o in group],
        "resource_accounting": {
            "usage": total_usage,
            "model_requests": total_usage.get("model_steps"),
            "model_requests_semantics": "successful model step finishes; failed transport requests unknown",
            "tool_calls": tool_calls,
            "tool_failures": failures,
            "failed_requests": None,
            "instrumentation_error_logs": [
                str(p)
                for p in (attempt / "traces").glob("*/stderr.log")
                if "MATEH_RECORDING_ERROR" in p.read_text(errors="replace")
            ],
            "model_initialization_overhead": "persistent server; amortization unavailable",
            "step_exhausted_trace_refs": step_exhausted,
        },
        "measurement_pairs": pairs,
        "extracted_checkers": checkers,
        "fixed_reference_checks": fixed,
        "decision_citations_candidate_modified_evidence": None,
        "raw_evidence_limitations": "Recorder captures successful tool returns before plugins; exceptions are unknown",
    }
    save(attempt / "measurement_pairs.json", pairs)
    save(attempt / "audit_result.json", result)
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--roots", type=Path, nargs="+", default=[config.RUNS])
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args(argv)
    rows, composers, failures, seen = [], [], [], set()
    for root in a.roots:
        for summary in root.rglob("summary.json"):
            if summary.resolve() in seen or any(x in summary.parts for x in ("context", "library")):
                continue
            seen.add(summary.resolve())
            try:
                doc = load(summary)
                if not isinstance(doc, dict) or "modes" not in doc:
                    continue
                r, c = inventory(summary)
                rows.extend(r)
                composers.extend(c)
            except (ValueError, OSError, TypeError, KeyError) as e:
                failures.append({"path": str(summary), "error": type(e).__name__})
    a.output.mkdir(parents=True, exist_ok=True, mode=0o700)
    save(a.output / "candidates.json", rows)
    save(a.output / "composers.json", composers)
    save(a.output / "unusable.json", failures)
    save(a.output / "manual_review.json", review_sheet(rows))
    counts = {
        key: sum(r["origin"] == key for r in rows)
        for key in ("NATURAL_MODEL_BENCHMARK", "CONTROLLED_EXECUTOR_FIXTURE", "UNKNOWN")
    }
    save(
        a.output / "inventory_summary.json",
        {
            "candidate_records_by_origin": counts,
            "natural_nonempty_candidates": sum(
                r["nonempty"] and r["origin"] == "NATURAL_MODEL_BENCHMARK" for r in rows
            ),
            "unusable_summaries": len(failures),
            "review_sample_count": len(review_sheet(rows)),
            "fixture_note": "PAVE/CITE frozen replay pools are synthetic and are not schedule candidate records",
        },
    )
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
