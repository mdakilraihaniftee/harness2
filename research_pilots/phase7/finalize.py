"""Compile every Phase 7 session record into results/phase7_summary.json (+ markdown tables).

Reads the per-session ``results/live/*/result.json`` (the raw records), never the per-run
summaries, so post-hoc display fixes cannot change the numbers.  The ``step_limit_message``
diagnostic is recomputed here for records written before it existed; validity is untouched.
"""

from __future__ import annotations

import collections
import json

from . import RESULTS
from .live import step_limit_in_text


def _utility(r: dict):
    h = r.get("hidden_offline_evaluation") or {}
    return h.get("utility", h.get("hidden_utility"))


def load() -> list[dict]:
    rows = []
    for f in sorted((RESULTS / "live").glob("*/result.json")):
        r = json.loads(f.read_text())
        step_msg = step_limit_in_text(r.get("final_notes", ""))
        cat = r.get("failure_category")
        if not r["valid_research_result"] and (r["tool_trace"]["step_exhausted"] or step_msg) and not r["transport_error"]:
            cat = "STEP_BUDGET_EXHAUSTED"
        rows.append({
            "identity": r["repetition_identity"], "sample_id": r["sample_id"],
            "experiment_id": r.get("experiment_id", "phase7-local-composer"), "model": r["model"],
            "condition_id": r["condition_id"], "steps": r["configured_step_limit"],
            "valid": r["valid_research_result"], "decision": r["decision"],
            "selected_harness": r["selected_harness"], "hidden_utility": _utility(r),
            "failure_category": cat or ("NONE" if r["valid_research_result"] else "MODEL_PROTOCOL_FAILURE"),
            "tool_calls": r["tool_trace"]["tool_call_count"], "wall_s": r["wall_s"],
            "gateway_requests": (r.get("gateway_usage") or {}).get("requests"),
            "prompt_tokens": (r.get("gateway_usage") or {}).get("prompt_tokens"),
            "completion_tokens": (r.get("gateway_usage") or {}).get("completion_tokens"),
            "effective_prompt_hash": r["effective_prompt_hash"], "frozen_evidence_hash": r.get("frozen_evidence_hash"),
            "model_fingerprint": r["model_configuration_fingerprint"], "cache_hit": r["cache_hit"],
        })
    return rows


def table(rows: list[dict]) -> dict:
    cells = collections.defaultdict(list)
    for r in rows:
        cells[(r["model"], r["experiment_id"], r["condition_id"])].append(r)
    out = []
    for (model, exp, cid), rs in sorted(cells.items()):
        out.append({
            "model": model, "experiment_id": exp, "condition_id": cid, "n": len(rs),
            "steps": sorted({r["steps"] for r in rs}),
            "valid": sum(r["valid"] for r in rs),
            "selected": dict(collections.Counter(r["selected_harness"] for r in rs)),
            "valid_selected": dict(collections.Counter(r["selected_harness"] for r in rs if r["valid"])),
            "utility_1": sum(1 for r in rs if r["hidden_utility"] == 1.0),
            "failures": dict(collections.Counter(r["failure_category"] for r in rs if not r["valid"])),
            "mean_wall_s": round(sum(r["wall_s"] for r in rs) / len(rs), 1),
            "mean_tool_calls": round(sum(r["tool_calls"] for r in rs) / len(rs), 1),
        })
    return out


def main() -> int:
    rows = load()
    cells = table(rows)
    aborted = [json.loads(p.read_text()) for p in (RESULTS / "aborted").glob("*/ABORTED.json")]
    summary = {
        "sessions": len(rows), "valid_sessions": sum(r["valid"] for r in rows),
        "cache_hits": sum(r["cache_hit"] for r in rows),
        "gateway_requests": sum(r["gateway_requests"] or 0 for r in rows),
        "hosted_provider_requests": 0, "provider_cost_usd": 0.0, "external_judge_calls": 0,
        "cells": cells, "aborted_infrastructure_runs": aborted, "sessions_detail": rows,
    }
    (RESULTS / "phase7_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    lines = ["| model | experiment | condition | steps | n | valid | valid selections | all selections | utility=1 | invalid causes |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for c in cells:
        lines.append(f"| {c['model'].split('/')[-1]} | {c['experiment_id']} | {c['condition_id']} | "
                     f"{','.join(map(str, c['steps']))} | {c['n']} | {c['valid']} | {c['valid_selected']} | "
                     f"{c['selected']} | {c['utility_1']} | {c['failures']} |")
    (RESULTS / "phase7_table.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nsessions={summary['sessions']} valid={summary['valid_sessions']} cache_hits={summary['cache_hits']} "
          f"gateway_requests={summary['gateway_requests']} aborted={len(aborted)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
