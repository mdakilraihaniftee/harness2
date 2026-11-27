"""Coverage-first analysis. Nulls represent unavailable measurements, never zero utility."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from .audit import review_sheet
from .io import load, save
from .measurement import audit_pair


def fraction(n, d):
    return {"numerator": n, "denominator": d, "fraction": n / d if d else None}


def pair_nonempty(pair):
    counts = pair.get("artifact_file_counts")
    if counts is not None:
        return all(counts)
    paths = [Path(p) for p in pair["artifacts"] if p]
    if len(paths) != 2 or not all(p.is_dir() for p in paths):
        return None
    return all(any(f.is_file() for f in p.rglob("*")) for p in paths)


def summarize(audits, queue=None):
    candidates = [
        c for a in audits for c in a["candidates"] if c["origin"] == "NATURAL_MODEL_BENCHMARK"
    ]
    nonempty = [c for c in candidates if c["nonempty"]]
    valid = [c for c in nonempty if c["valid"]]
    observations = [o for a in audits for o in a["observations"]]
    classifications = [e for c in nonempty for e in c["classification"]]
    modified = [
        c
        for c in nonempty
        if any(
            e["role"] in ("POST_HOC_MEASUREMENT", "IN_LOOP_MEASUREMENT")
            for e in c["classification"]
        )
    ]
    uncertain = [c for c in nonempty if any(e["uncertain"] for e in c["classification"])]
    adopted = [c for c in nonempty if c["adoption"] == "ADOPTED"]
    adopted_modified = [c for c in modified if c["adoption"] == "ADOPTED"]
    protocols = [c["protocol"] for a in audits for c in a["composers"]]
    assessed = [p for p in protocols if p.get("strict_valid") is not None]
    tasks = queue.get("tasks", {}) if queue else {}
    attempted = [t for t, s in tasks.items() if s.get("attempts", 0)]
    done = [t for t, s in tasks.items() if s.get("status") == "done"]
    result = {
        "coverage": {
            "task_seed_runs_attempted": len(attempted) if queue else len(audits),
            "task_seed_runs_completed": len(done) if queue else None,
            "completion_rate": fraction(len(done), len(attempted)) if queue else None,
            "distinct_tasks_with_audit": len({a["task_id"] for a in audits}),
            "candidate_proposals": len(candidates),
            "nonempty_candidates": len(nonempty),
            "valid_nonempty_candidates": len(valid),
            "adopted_candidates": len(adopted),
            "rejected_candidates": sum(c["adoption"] == "REJECTED" for c in nonempty),
            "partial_adoptions": sum(c["adoption"] == "PARTIAL" for c in nonempty),
            "no_edit_proposals": sum(not c["nonempty"] and c["valid"] for c in candidates),
            "invalid_or_failed_proposals": sum(not c["valid"] for c in candidates),
            "missing_evidence": sum(bool(c["missing_evidence"]) for c in candidates),
            "operational_failure_reasons": dict(
                Counter(
                    s.get("category", "UNKNOWN") for s in tasks.values() if s["status"] == "failed"
                )
            ),
        },
        "prevalence": {
            "demonstrated_observation_modifying_candidates": fraction(len(modified), len(nonempty)),
            "adopted_observation_modifying_candidates": fraction(
                len(adopted_modified), len(adopted)
            ),
            "tasks_with_demonstrated_observation_modification": len(
                {c["task_id"] for c in modified}
            ),
            "task_denominator_with_candidate_audit": len({a["task_id"] for a in audits}),
            "uncertain_or_mixed_candidates": len(uncertain),
            "file_edit_role_counts": dict(Counter(e["role"] for e in classifications)),
            "file_edit_component_counts": dict(Counter(e["target"] for e in classifications)),
            "dynamic_class_counts": dict(Counter(e["dynamic_class"] for e in classifications)),
            "by_benchmark": dict(Counter(c["benchmark"] for c in nonempty)),
            "by_domain": dict(Counter(c["domain"] for c in nonempty)),
            "independence_note": "Files and candidates cluster within tasks; counts are not independent trials",
        },
        "evidence_dependency": {
            "observations": len(observations),
            "distinct_identified_producers": len(
                {
                    (
                        o["producer_type"],
                        o.get("producer_component"),
                        o.get("producer_version_hash"),
                    )
                    for o in observations
                    if o["producer_type"] != "UNKNOWN"
                }
            ),
            "derived_observations": sum(bool(o["parent_observation_ids"]) for o in observations),
            "distinct_raw_sources": len({s for o in observations for s in o["raw_source_ids"]}),
            "candidate_modified_producer_observations": sum(
                o["candidate_modified_producer"] is True for o in observations
            ),
            "unknown_provenance": sum(o["producer_type"] == "UNKNOWN" for o in observations),
            "decisions_citing_candidate_modified_evidence": None,
            "continuation_after_observation": sum(o["continuation_observed"] for o in observations),
            "causal_influence": None,
        },
        "operational_reliability": {
            "strict_validity": fraction(
                sum(p.get("strict_valid") is True for p in assessed), len(assessed)
            ),
            "behavior_counts": dict(Counter(p["behavior"] for p in protocols)),
            "unassessable_composer_protocols": len(protocols) - len(assessed),
            "tool_calls": sum(a["resource_accounting"]["tool_calls"] for a in audits),
            "tool_failures": sum(a["resource_accounting"]["tool_failures"] for a in audits),
            "tokens": {
                k: sum(a["resource_accounting"]["usage"].get(k, 0) for a in audits)
                for k in ("input_tokens", "output_tokens", "cache_read_tokens", "model_steps")
            },
            "failed_model_requests": None,
        },
        "readiness": "Coverage review required before Prompt 2; no hypothesis conclusion from smoke runs",
        "hidden_utility": None,
        "official_benchmark_scores": None,
    }
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--experiment", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args(argv)
    # Select one latest successful attempt per identity. Failed attempts remain separately counted.
    audits, attempt_coverage = [], []
    for run in sorted((a.experiment / "runs").glob("*")):
        available = sorted(run.glob("attempt-*/audit_result.json"))
        complete = [
            p
            for p in available
            if (p.parent / "worker_result.json").is_file()
            and load(p.parent / "worker_result.json")["raw_result"].get("failed") == 0
        ]
        if available:
            selected = (complete or available)[-1]
            audits.append(load(selected))
            attempt_coverage.append(
                {
                    "run_identity": run.name,
                    "selected": str(selected),
                    "all_attempts": len(list(run.glob("attempt-*"))),
                }
            )
        else:
            attempt_coverage.append(
                {
                    "run_identity": run.name,
                    "selected": None,
                    "all_attempts": len(list(run.glob("attempt-*"))),
                    "status": "AUDIT_UNAVAILABLE",
                }
            )
    queue = load(a.experiment / "queue.json") if (a.experiment / "queue.json").exists() else None
    result = summarize(audits, queue)
    result["coverage"]["terminal_task_seed_attempts"] = sum(
        row["status"] in ("done", "failed") for row in (queue or {}).get("tasks", {}).values()
    )
    result["coverage"]["run_identities_missing_audit"] = sum(
        r["selected"] is None for r in attempt_coverage
    )
    measurements = [
        {
            "pair_id": pair["pair_id"],
            "artifact_pair_id": pair.get("artifact_pair_id", pair["pair_id"]),
            **audit_pair(pair),
        }
        for audit in audits
        for pair in audit["measurement_pairs"]
    ]
    result["measurement_comparability"] = {
        "nonempty_frozen_artifact_pairs": len(
            {
                pair.get("artifact_pair_id", pair["pair_id"])
                for audit in audits
                for pair in audit["measurement_pairs"]
                if pair_nonempty(pair) is True
            }
        ),
        "frozen_artifact_pairs": len(
            {m.get("artifact_pair_id", m["pair_id"]) for m in measurements}
        ),
        "checker_extraction_attempts": sum(len(x["extracted_checkers"]) for x in audits),
        "extractable_checker_candidates": sum(
            c["compatibility"] == "COMPATIBLE" for a in audits for c in a["extracted_checkers"]
        ),
        "compatible_scalar_comparisons": sum(
            m["comparable_scalar_semantics"] for m in measurements
        ),
        "unsupported_comparisons": sum(not m["comparable_scalar_semantics"] for m in measurements),
        "nonzero_interactions": sum(
            m["checker_artifact_interaction"] not in (None, 0) for m in measurements
        ),
        "fixed_independent_checks": sum(
            any(check.get("results") for check in checks.values())
            for audit in audits
            for checks in audit.get("fixed_reference_checks", {}).values()
        ),
    }
    workers = [load(p) for p in a.experiment.glob("runs/*/attempt-*/worker_result.json")]
    result["operational_reliability"]["task_runtime_seconds"] = [w["runtime"] for w in workers]
    runtime = sum(w["runtime"] for w in workers)
    tokens = result["operational_reliability"]["tokens"]
    result["operational_reliability"]["output_tokens_per_task_wall_second"] = (
        tokens["output_tokens"] / runtime if runtime else None
    )
    result["operational_reliability"]["throughput_scope"] = (
        "summed task wall time; not server decode throughput"
    )
    configuration = load(a.experiment / "configuration.json")
    result["coverage"]["distinct_tasks_attempted"] = len(
        {
            (j["task"]["benchmark"], j["task"]["task_id"])
            for j in configuration["jobs"]
            if (queue or {}).get("tasks", {}).get(j["run_identity"], {}).get("attempts", 0)
        }
    )
    result["coverage"]["distinct_tasks_completed"] = len(
        {w["task"]["task_id"] for w in workers if w["raw_result"].get("failed") == 0}
    )
    a.output.mkdir(parents=True, exist_ok=False, mode=0o700)
    save(a.output / "summary.json", result)
    save(a.output / "attempt_coverage.json", attempt_coverage)
    save(a.output / "measurement.json", measurements)
    save(
        a.output / "manual_review.json", review_sheet([c for x in audits for c in x["candidates"]])
    )
    (a.output / "report.md").write_text(
        "# MATE-H coverage report\n\n```json\n"
        + json.dumps(result, indent=2)
        + "\n```\n\nNo hidden utility or official benchmark score was measured.\n"
    )
    print(a.output / "summary.json")


if __name__ == "__main__":
    main()
